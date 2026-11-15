"""Migrar el fiado pendiente desde la base SQLite del sistema anterior."""
import sqlite3
import uuid
from decimal import Decimal

import pytest

from pos_api.errores import ErrorNegocio
from pos_api.migrar_creditos import leer_pendientes, migrar

_ESQUEMA = """
CREATE TABLE clientes (id INTEGER PRIMARY KEY, nombre TEXT, tipo_documento TEXT, documento TEXT,
    direccion TEXT, telefono TEXT, email TEXT, activo INTEGER, limite_credito REAL, dias_credito INTEGER);
CREATE TABLE creditos (id INTEGER PRIMARY KEY, cliente_id INTEGER, tipo TEXT, monto REAL, fecha TEXT,
    fecha_vencimiento TEXT, venta_id INTEGER, metodo_pago TEXT, sesion_id INTEGER, notas TEXT, cargo_id INTEGER);
CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT);
CREATE TABLE combos (id INTEGER PRIMARY KEY, nombre TEXT);
CREATE TABLE insumos (id INTEGER PRIMARY KEY, nombre TEXT);
CREATE TABLE detalle_venta (id INTEGER PRIMARY KEY, venta_id INTEGER, producto_id INTEGER, combo_id INTEGER,
    insumo_id INTEGER, cantidad REAL, precio_unit REAL, subtotal REAL);
INSERT INTO productos VALUES (1, 'Gaseosa'), (2, 'Perro  caliente');
INSERT INTO combos VALUES (1, 'Combo amigos');
INSERT INTO insumos VALUES (1, 'Queso');
-- Venta 11: 2 gaseosas en dos líneas, un perro, un combo, queso extra y una línea sin artículo.
INSERT INTO detalle_venta VALUES (1, 11, 1, NULL, NULL, 1, 0, 0), (2, 11, 2, NULL, NULL, 1, 0, 0),
    (3, 11, 1, NULL, NULL, 1, 0, 0), (4, 11, NULL, 1, NULL, 1, 0, 0), (5, 11, NULL, NULL, 1, 0.5, 0, 0),
    (6, 11, NULL, NULL, NULL, 1, 0, 0);
"""


@pytest.fixture
def vieja(tmp_path):
    """Base vieja con nombres únicos. Ana: un cargo pagado a medias por un
    abono ligado, otro sin tocar y uno pagado por un abono suelto. Beto: lo
    pagó todo. Eliminar: se omite."""
    s = uuid.uuid4().hex[:6]
    doc = str(uuid.uuid4().int)[:10]
    ruta = tmp_path / "elg_pos.db"
    con = sqlite3.connect(ruta)
    con.executescript(_ESQUEMA)
    con.executemany("INSERT INTO clientes VALUES (?,?,?,?,?,?,?,?,?,?)", [
        (1, f"Ana  {s}", "CC", doc, None, "300", None, 1, 10000, 15),
        (2, f"Beto {s}", "CONSUMIDOR_FINAL", "", None, None, None, 1, 50000, 30),
        (3, f"Eliminar {s}", "CONSUMIDOR_FINAL", "-", None, None, None, 1, 0, 30),
    ])
    con.executemany("INSERT INTO creditos VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
        (1, 1, "cargo", 8000, "2026-08-01 20:00:00", "2026-08-16", 11, None, None, None, None),
        (2, 1, "cargo", 6000, "2026-09-01 21:00:00", "2026-09-16", None, None, None, "Saldo de fiado migrado del sistema anterior", None),
        (3, 1, "cargo", 2000, "2026-07-01 10:00:00", "2026-07-16", 12, None, None, None, None),
        (4, 1, "abono", 3000, "2026-08-05 10:00:00", None, None, "efectivo", 1, None, 1),
        (5, 1, "abono", 2000, "2026-08-06 10:00:00", None, None, "efectivo", 1, None, None),
        (6, 2, "cargo", 5000, "2026-08-01 20:00:00", "2026-08-31", 13, None, None, None, None),
        (7, 2, "abono", 5000, "2026-08-02 20:00:00", None, None, "efectivo", 1, None, None),
        (8, 3, "cargo", 4000, "2026-08-01 20:00:00", "2026-08-31", None, None, None, "x", None),
    ])
    con.commit()
    con.close()
    return str(ruta), s, doc


def test_lee_solo_lo_pendiente(vieja):
    ruta, s, doc = vieja
    clientes, omitidos = leer_pendientes(ruta)
    assert [c.nombre for c in clientes] == [f"Ana {s}"]
    assert omitidos == [f"Eliminar {s} (debe $4.000)"]
    ana = clientes[0]
    assert (ana.tipo, ana.documento, ana.saldo) == ("13", doc, Decimal(11000))
    # El abono suelto paga el que vence primero (el de julio); el ligado, su cargo.
    assert [(c.id, c.pendiente) for c in ana.cargos] == [(1, 5000), (2, 6000)]
    assert ana.cargos[0].nota() == ("Sistema anterior: venta #11: 2× Gaseosa, Perro caliente, Combo amigos, "
                                    "0,5× Queso (quedaban $5.000 de $8.000)")
    assert ana.cargos[1].nota() == "Sistema anterior: saldo que venía de antes"


def test_migra_y_no_duplica(vieja, bd):
    ruta, s, doc = vieja
    clientes, _ = leer_pendientes(ruta)
    with bd.transaction():
        resumen = migrar(bd, clientes)
    assert resumen[0]["accion"] == "nuevo"
    fila = bd.execute(
        """SELECT s.saldo, s.limite_credito, s.dias_credito, s.cargos_vencidos, t.numero_identificacion
             FROM v_saldos_clientes s JOIN terceros t ON t.id = s.cliente_id WHERE t.nombre = %s""",
        (f"Ana {s}",)).fetchone()
    # El cupo sube a lo que debe para no quedar sobre el límite.
    assert fila == {"saldo": 11000, "limite_credito": 11000, "dias_credito": 15,
                    "cargos_vencidos": 2, "numero_identificacion": doc}

    with bd.transaction():
        assert migrar(bd, leer_pendientes(ruta)[0])[0]["accion"] == "ya migrado, se salta"
    assert bd.execute("SELECT count(*) AS n FROM cargos_credito c JOIN terceros t ON t.id = c.cliente_id "
                      "WHERE t.nombre = %s", (f"Ana {s}",)).fetchone()["n"] == 2


def test_usa_el_tercero_que_ya_existe(vieja, bd):
    ruta, s, doc = vieja
    with bd.transaction():
        tid = bd.execute("INSERT INTO terceros (nombre) VALUES (%s) RETURNING id", (f" ana {s} ",)).fetchone()["id"]
        bd.execute("INSERT INTO clientes (tercero_id, limite_credito) VALUES (%s, 90000)", (tid,))
    clientes, _ = leer_pendientes(ruta)
    clientes[0].documento = clientes[0].tipo = None  # sin documento: lo encuentra por nombre
    with bd.transaction():
        assert migrar(bd, clientes)[0]["accion"] == "ya existía (por nombre)"
    assert bd.execute("SELECT limite_credito, saldo FROM v_saldos_clientes WHERE cliente_id = %s",
                      (tid,)).fetchone() == {"limite_credito": 90000, "saldo": 11000}


def test_nombre_ambiguo_no_guarda_nada(vieja, bd):
    ruta, s, _ = vieja
    with bd.transaction():
        bd.execute("INSERT INTO terceros (nombre) VALUES (%s), (%s)", (f"Ana {s}", f"ANA {s}"))
    clientes, _ = leer_pendientes(ruta)
    clientes[0].documento = clientes[0].tipo = None
    with pytest.raises(ErrorNegocio, match="Hay 2 terceros"):
        with bd.transaction():
            migrar(bd, clientes)


def test_homonimo_con_otra_cedula_es_otra_persona(vieja, bd):
    ruta, s, doc = vieja
    with bd.transaction():
        bd.execute("""INSERT INTO terceros (nombre, tipo_identificacion_id, numero_identificacion)
                      SELECT %s, id, %s FROM tipos_identificacion WHERE codigo = '13'""", (f"Ana {s}", doc + "9"))
    with bd.transaction():
        assert migrar(bd, leer_pendientes(ruta)[0])[0]["accion"] == "nuevo"


def test_por_nombre_sin_cedula_le_pone_la_cedula(vieja, bd):
    ruta, s, doc = vieja
    tid = bd.execute("INSERT INTO terceros (nombre) VALUES (%s) RETURNING id", (f"ana {s}",)).fetchone()["id"]
    with bd.transaction():
        assert migrar(bd, leer_pendientes(ruta)[0])[0]["accion"] == "ya existía (por nombre)"
    assert bd.execute("SELECT numero_identificacion FROM terceros WHERE id = %s", (tid,)).fetchone() == {
        "numero_identificacion": doc}


def test_abono_ligado_que_sobra_pasa_a_otros_cargos(tmp_path):
    ruta = tmp_path / "v.db"
    con = sqlite3.connect(ruta)
    con.executescript(_ESQUEMA)
    con.execute("INSERT INTO clientes VALUES (1, 'Caro', 'CC', '', NULL, NULL, NULL, 1, 0, 10)")
    con.executemany("INSERT INTO creditos VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
        (1, 1, "cargo", 3000, "2026-08-01 20:00:00", None, 5, None, None, None, None),
        (2, 1, "cargo", 5000, "2026-08-02 20:00:00", "2026-09-01", 6, None, None, None, None),
        (3, 1, "abono", 4000, "2026-08-03 20:00:00", None, None, "efectivo", 1, None, 1),
    ])
    con.commit()
    con.close()
    (caro,), _ = leer_pendientes(str(ruta))
    assert (caro.documento, [(c.id, c.pendiente, c.vence) for c in caro.cargos]) == (None, [(2, 4000, "2026-09-01")])


def test_sin_cedula_encuentra_al_que_ya_la_tiene(vieja, bd):
    """Sin cédula en la base vieja: el cajero pudo registrarlo ya con cédula."""
    ruta, s, doc = vieja
    tid = bd.execute("""INSERT INTO terceros (nombre, tipo_identificacion_id, numero_identificacion)
                        SELECT %s, id, %s FROM tipos_identificacion WHERE codigo = '13' RETURNING id""",
                     (f"Ana {s}", doc + "7")).fetchone()["id"]
    clientes, _ = leer_pendientes(ruta)
    clientes[0].documento = clientes[0].tipo = None
    with bd.transaction():
        assert migrar(bd, clientes)[0]["accion"] == "ya existía (por nombre)"
    assert bd.execute("SELECT numero_identificacion FROM terceros WHERE id = %s", (tid,)).fetchone() == {
        "numero_identificacion": doc + "7"}


def test_unir_manda_el_fiado_a_otro_nombre(vieja, bd):
    ruta, s, _ = vieja
    tid = bd.execute("INSERT INTO terceros (nombre) VALUES (%s) RETURNING id", (f"Ana Zárate {s}",)).fetchone()["id"]
    with bd.transaction():
        r = migrar(bd, leer_pendientes(ruta)[0], {f"ana {s}": f"Ana Zárate {s}"})
    assert r[0]["accion"] == f"unido a Ana Zárate {s}"
    assert bd.execute("SELECT saldo FROM v_saldos_clientes WHERE cliente_id = %s", (tid,)).fetchone() == {"saldo": 11000}


def test_unir_con_nombres_que_no_existen(vieja, bd):
    ruta, s, _ = vieja
    clientes, _ = leer_pendientes(ruta)
    with pytest.raises(ErrorNegocio, match="no hay un cliente con deuda"):
        migrar(bd, clientes, {"Nadie": f"Ana {s}"})
    with pytest.raises(ErrorNegocio, match="no existe un cliente llamado"):
        with bd.transaction():
            migrar(bd, clientes, {f"Ana {s}": f"Nadie {s}"})
