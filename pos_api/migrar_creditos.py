"""
pos_api/migrar_creditos.py — Pasa el fiado pendiente del sistema anterior.

Lee la base SQLite del POS de escritorio (elg_pos.db, tablas clientes y
creditos) y crea en Postgres un cargo por cada fiado que quedó sin pagar, con
su fecha y su vencimiento originales. Los abonos viejos no se pasan (en el
sistema nuevo un abono exige un turno de caja): se descuentan del cargo, y el
cargo nuevo es solo lo que faltaba por pagar.

Solo pasan los clientes que deben algo. Si el cliente ya existe en el sistema
nuevo (mismo documento o, sin documento, mismo nombre) se usa ese; si no, se
crea. Un cliente al que ya se le pasó su fiado se salta, así que correrlo dos
veces no duplica nada.

La nota de cada cargo dice de qué venta salió y qué se compró. Con --unir
"Viejo=Nuevo" el fiado de un cliente viejo va a un cliente que ya existe con
otro nombre (se puede repetir).

Sin --aplicar solo muestra lo que haría (lo hace todo y lo deshace al final):

    ELG_DATABASE_URL=... python -m pos_api.migrar_creditos elg_pos.db
    ELG_DATABASE_URL=... python -m pos_api.migrar_creditos elg_pos.db --aplicar
    ... elg_pos.db --unir "Juan Pablo=Juan Pablo Zarate" --aplicar
"""
import argparse
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from pos_api.auditoria import auditar
from pos_api.config import DATABASE_URL, ZONA_HORARIA
from pos_api.db import migraciones_pendientes
from pos_api.errores import ErrorNegocio
from pos_api.servicios.comun import normalizar_documento, pesos, sin_tildes, tipo_identificacion_id

# Las notas de los cargos pasados empiezan así: marcan al cliente como ya migrado.
MARCA = "Sistema anterior"
# Filas que no son clientes de verdad (marcadas para borrar, mesas).
OMITIR = re.compile(r"^\s*(eliminar|mesa)\b", re.IGNORECASE)
# Tipos de documento del sistema viejo → código DIAN.
TIPOS = {"CC": "13", "CE": "22", "TI": "12", "NIT": "31"}
CENTAVO = Decimal("0.01")
# Lo comprado que se copia en la nota del cargo, como mucho.
MAX_COMPRO = 250


@dataclass
class Cargo:
    id: int
    monto: Decimal
    pendiente: Decimal
    fecha: str
    vence: str
    venta_id: int | None
    notas: str | None
    compro: str | None = None  # lo que se llevó en esa venta: "2× Gaseosa, Perro caliente"

    def nota(self) -> str:
        if self.venta_id is not None:
            origen = f"venta #{self.venta_id}"
            if self.notas:
                origen += f", {self.notas}"
            if self.compro:
                origen += f": {self.compro}"
        else:
            origen = self.notas or "cargo manual"
        if origen.startswith("Saldo de fiado migrado"):
            origen = "saldo que venía de antes"
        texto = f"{MARCA}: {origen}"
        if self.pendiente < self.monto:
            texto += f" (quedaban {pesos(self.pendiente)} de {pesos(self.monto)})"
        return texto


@dataclass
class Cliente:
    id: int
    nombre: str
    tipo: str | None
    documento: str | None
    direccion: str | None
    telefono: str | None
    email: str | None
    limite: Decimal
    dias: int
    activo: bool
    cargos: list[Cargo] = field(default_factory=list)

    @property
    def saldo(self) -> Decimal:
        return sum((c.pendiente for c in self.cargos), Decimal(0))


def _dinero(valor) -> Decimal:
    return Decimal(str(valor or 0)).quantize(CENTAVO)


def _texto(valor) -> str | None:
    valor = (valor or "").strip()
    return valor if valor and valor.lower() not in ("-", "no aplica", "none") else None


def _documento(tipo_viejo: str, numero: str | None) -> tuple[str | None, str | None]:
    """(código DIAN, número) o (None, None) si no hay un documento usable
    (consumidor final, vacío, solo ceros, letras en una cédula)."""
    tipo = TIPOS.get(tipo_viejo)
    numero = _texto(numero)
    if tipo is None or numero is None:
        return None, None
    try:
        numero = normalizar_documento(tipo, numero)
    except ErrorNegocio:
        return None, None
    return (None, None) if set(numero) <= {"0", "-"} else (tipo, numero)


def _cantidad(valor: float) -> str:
    return str(int(valor)) if float(valor).is_integer() else f"{valor:g}".replace(".", ",")


def _leer_compras(vieja, cargos: list[Cargo]) -> None:
    """Llena cargo.compro con lo que se llevó en su venta ("2× Gaseosa,
    Perro caliente"). Las líneas sin artículo (inscripciones) no salen."""
    por_venta: dict[int, dict[str, float]] = {}
    for r in vieja.execute(
            """SELECT d.venta_id, COALESCE(p.nombre, cb.nombre, i.nombre) AS nombre, d.cantidad
                 FROM detalle_venta d
                 LEFT JOIN productos p ON p.id = d.producto_id
                 LEFT JOIN combos cb ON cb.id = d.combo_id
                 LEFT JOIN insumos i ON i.id = d.insumo_id
                WHERE COALESCE(p.nombre, cb.nombre, i.nombre) IS NOT NULL
                ORDER BY d.venta_id, d.id"""):
        items = por_venta.setdefault(r["venta_id"], {})
        nombre = " ".join(r["nombre"].split())
        items[nombre] = items.get(nombre, 0) + r["cantidad"]
    for cargo in cargos:
        items = por_venta.get(cargo.venta_id)
        if items:
            texto = ", ".join(n if q == 1 else f"{_cantidad(q)}× {n}" for n, q in items.items())
            cargo.compro = texto if len(texto) <= MAX_COMPRO else texto[:MAX_COMPRO - 1].rstrip(", ") + "…"


def leer_pendientes(ruta: str) -> tuple[list[Cliente], list[str]]:
    """Clientes con fiado pendiente en la base vieja, cada uno con sus cargos
    pendientes. Los abonos ligados a un cargo se descuentan de ese cargo; los
    sueltos, de los que vencen primero. Retorna (clientes, omitidos)."""
    vieja = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True)
    vieja.row_factory = sqlite3.Row
    try:
        clientes: dict[int, Cliente] = {}
        for r in vieja.execute("SELECT * FROM clientes"):
            tipo, numero = _documento(r["tipo_documento"], r["documento"])
            clientes[r["id"]] = Cliente(
                id=r["id"], nombre=" ".join(r["nombre"].split()), tipo=tipo, documento=numero,
                direccion=_texto(r["direccion"]), telefono=_texto(r["telefono"]), email=_texto(r["email"]),
                limite=_dinero(r["limite_credito"]), dias=max(int(r["dias_credito"] or 30), 1),
                activo=bool(r["activo"]))

        cargos: dict[int, tuple[int, Cargo]] = {}
        for r in vieja.execute("SELECT * FROM creditos WHERE tipo = 'cargo'"):
            if r["cliente_id"] not in clientes:
                raise ValueError(f"El cargo {r['id']} es de un cliente ({r['cliente_id']}) que ya no existe.")
            # Sin vencimiento: según los días de crédito del cliente.
            vence = r["fecha_vencimiento"] or str(
                datetime.fromisoformat(r["fecha"]).date() + timedelta(days=clientes[r["cliente_id"]].dias))
            cargos[r["id"]] = (r["cliente_id"], Cargo(
                id=r["id"], monto=_dinero(r["monto"]), pendiente=_dinero(r["monto"]), fecha=r["fecha"],
                vence=vence, venta_id=r["venta_id"], notas=_texto(r["notas"])))

        _leer_compras(vieja, [c for _, c in cargos.values()])

        abonos = vieja.execute(
            "SELECT * FROM creditos WHERE tipo = 'abono' ORDER BY cargo_id IS NULL, fecha, id").fetchall()
        for a in abonos:
            resto = _dinero(a["monto"])
            # Primero su cargo (si está ligado); lo que sobre, los que vencen primero.
            destino = sorted((c for cid, c in cargos.values() if cid == a["cliente_id"] and c.pendiente > 0),
                             key=lambda c: (c.vence, c.fecha, c.id))
            if a["cargo_id"] is not None:
                if a["cargo_id"] not in cargos or cargos[a["cargo_id"]][0] != a["cliente_id"]:
                    raise ValueError(f"El abono {a['id']} está ligado a un cargo que no existe o es de otro cliente.")
                ligado = cargos[a["cargo_id"]][1]
                destino = [ligado] + [c for c in destino if c is not ligado]
            for cargo in destino:
                tomado = min(resto, cargo.pendiente)
                cargo.pendiente -= tomado
                resto -= tomado
            if resto > 0:
                raise ValueError(f"El abono {a['id']} paga más de lo que debía el cliente.")
    finally:
        vieja.close()

    for cliente_id, cargo in sorted(cargos.values(), key=lambda x: (x[1].fecha, x[1].id)):
        if cargo.pendiente > 0:
            clientes[cliente_id].cargos.append(cargo)
    con_deuda = [c for c in clientes.values() if c.cargos]
    omitidos = [c for c in con_deuda if OMITIR.match(c.nombre)]
    return ([c for c in con_deuda if c not in omitidos],
            [f"{c.nombre} (debe {pesos(c.saldo)})" for c in omitidos])


def _buscar_tercero(conn, cliente: Cliente):
    """Tercero existente para el cliente: por documento, o si no por nombre.
    Si el cliente viejo tiene documento, el nombre solo sirve contra
    terceros sin documento (un homónimo con otra cédula es otra persona); si
    no tiene, contra cualquiera (el cajero pudo registrarlo ya con cédula).
    Nunca CONSUMIDOR FINAL ni el propio negocio."""
    protegidos = "NOT t.es_consumidor_final AND t.id NOT IN (SELECT tercero_id FROM empresa)"
    if cliente.documento:
        fila = conn.execute(
            f"""SELECT t.id, {protegidos} AS libre
                  FROM terceros t JOIN tipos_identificacion ti ON ti.id = t.tipo_identificacion_id
                 WHERE ti.codigo = %s AND t.numero_identificacion = %s""",
            (cliente.tipo, cliente.documento)).fetchone()
        if fila and not fila["libre"]:
            raise ErrorNegocio(f"{cliente.nombre} tiene el documento {cliente.documento}, que es de "
                               "CONSUMIDOR FINAL o del propio negocio.")
        if fila:
            return fila["id"], "documento"
    tercero_id = _por_nombre(conn, cliente.nombre, solo_sin_documento=bool(cliente.documento))
    return (tercero_id, "nombre") if tercero_id else (None, None)


def _por_nombre(conn, nombre: str, solo_sin_documento: bool = False):
    """El tercero con ese nombre (sin tildes, mayúsculas ni espacios de más),
    None si no hay; dos con el mismo nombre es un error."""
    filas = conn.execute(
        """SELECT t.id FROM terceros t
            WHERE btrim(regexp_replace(normalizar(t.nombre), '\\s+', ' ', 'g')) = normalizar(%s)
              AND (NOT %s OR t.numero_identificacion IS NULL)
              AND NOT t.es_consumidor_final AND t.id NOT IN (SELECT tercero_id FROM empresa)""",
        (" ".join(nombre.split()), solo_sin_documento)).fetchall()
    if len(filas) > 1:
        raise ErrorNegocio(f"Hay {len(filas)} terceros llamados «{nombre}»: no sé a cuál pasarle el fiado.")
    return filas[0]["id"] if filas else None


def _clave(nombre: str) -> str:
    return " ".join(sin_tildes(nombre).split())


def migrar(conn, clientes: list[Cliente], unir: dict[str, str] | None = None) -> list[dict]:
    """Crea clientes y cargos. conn dentro de una transacción. unir = {nombre
    viejo: nombre de un tercero que ya existe} para mandar allá su fiado.
    Retorna una fila de resumen por cliente."""
    unir = {_clave(k): v for k, v in (unir or {}).items()}
    sin_usar = set(unir) - {_clave(c.nombre) for c in clientes}
    if sin_usar:
        raise ErrorNegocio(f"--unir: no hay un cliente con deuda llamado {', '.join(sorted(sin_usar))}.")
    resumen = []
    en_esta_corrida = set()  # dos filas viejas de la misma persona suman, no se saltan
    for cliente in clientes:
        destino = unir.get(_clave(cliente.nombre))
        if destino:
            tercero_id, por = _por_nombre(conn, destino), f"unido a {destino}"
            if tercero_id is None:
                raise ErrorNegocio(f"--unir: no existe un cliente llamado «{destino}».")
        else:
            tercero_id, por = _buscar_tercero(conn, cliente)
        fila = {"nombre": cliente.nombre, "saldo": cliente.saldo, "cargos": len(cliente.cargos)}
        if tercero_id is not None and tercero_id not in en_esta_corrida and conn.execute(
                "SELECT EXISTS (SELECT 1 FROM cargos_credito WHERE cliente_id = %s AND notas LIKE %s) AS ya",
                (tercero_id, MARCA + ":%")).fetchone()["ya"]:
            resumen.append({**fila, "accion": "ya migrado, se salta"})
            continue

        cupo = max(cliente.limite, cliente.saldo)
        if tercero_id is None:
            tercero_id = conn.execute(
                """INSERT INTO terceros (nombre, tipo_identificacion_id, numero_identificacion, direccion, telefono, email)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                (cliente.nombre, tipo_identificacion_id(conn, cliente.tipo), cliente.documento,
                 cliente.direccion, cliente.telefono, cliente.email)).fetchone()["id"]
            conn.execute("INSERT INTO clientes (tercero_id, limite_credito, dias_credito, activo) VALUES (%s, %s, %s, %s)",
                         (tercero_id, cupo, cliente.dias, cliente.activo))
            auditar(conn, None, "cliente",
                    f"Cliente traído del sistema anterior: {cliente.nombre} (cupo {pesos(cupo)}, {cliente.dias} días)",
                    "terceros", tercero_id)
            fila["accion"] = "nuevo"
        else:
            if por != "documento" and cliente.documento:
                conn.execute("""UPDATE terceros SET tipo_identificacion_id = %s, numero_identificacion = %s
                                 WHERE id = %s AND numero_identificacion IS NULL""",
                             (tipo_identificacion_id(conn, cliente.tipo), cliente.documento, tercero_id))
            actual = conn.execute("SELECT limite_credito, activo FROM clientes WHERE tercero_id = %s FOR UPDATE",
                                  (tercero_id,)).fetchone()
            if actual is None:
                conn.execute("INSERT INTO clientes (tercero_id, limite_credito, dias_credito, activo) VALUES (%s, %s, %s, true)",
                             (tercero_id, cupo, cliente.dias))
            elif actual["limite_credito"] < cupo:
                conn.execute("UPDATE clientes SET limite_credito = %s WHERE tercero_id = %s", (cupo, tercero_id))
            else:
                cupo = actual["limite_credito"]
            auditar(conn, None, "cliente",
                    f"Fiado del sistema anterior para {cliente.nombre} (ya existía, encontrado por {por}; cupo {pesos(cupo)})",
                    "terceros", tercero_id)
            fila["accion"] = por if destino else f"ya existía (por {por})"
            if actual is not None and not actual["activo"]:
                fila["accion"] += ", OJO: está desactivado"

        conn.cursor().executemany(
            """INSERT INTO cargos_credito (cliente_id, monto, creado_en, vence_en, notas)
               VALUES (%s, %s, %s::timestamp AT TIME ZONE %s, %s, %s)""",
            [(tercero_id, c.pendiente, c.fecha, ZONA_HORARIA, c.vence, c.nota()) for c in cliente.cargos])
        auditar(conn, None, "credito",
                f"Fiado del sistema anterior: {len(cliente.cargos)} cargos por {pesos(cliente.saldo)} a {cliente.nombre}",
                "terceros", tercero_id)
        en_esta_corrida.add(tercero_id)
        resumen.append({**fila, "cupo": cupo})
    return resumen


def main() -> None:
    parser = argparse.ArgumentParser(description="Pasa el fiado pendiente del sistema anterior (elg_pos.db).")
    parser.add_argument("base_vieja", help="ruta a elg_pos.db")
    parser.add_argument("--aplicar", action="store_true", help="guardar (sin esto solo muestra lo que haría)")
    parser.add_argument("--unir", action="append", default=[], metavar="VIEJO=NUEVO",
                        help="mandar el fiado del cliente viejo VIEJO al cliente NUEVO que ya existe")
    args = parser.parse_args()
    if any("=" not in u for u in args.unir):
        sys.exit('--unir va así: --unir "Nombre viejo=Nombre en el sistema nuevo"')
    unir = dict(tuple(x.strip() for x in u.split("=", 1)) for u in args.unir)

    if not DATABASE_URL:
        sys.exit("Falta ELG_DATABASE_URL.")
    pendientes = migraciones_pendientes(DATABASE_URL)
    if pendientes:
        sys.exit(f"La base tiene migraciones pendientes ({', '.join(pendientes)}): corre db/migrar.py primero.")

    try:
        clientes, omitidos = leer_pendientes(args.base_vieja)
    except (ValueError, sqlite3.Error) as exc:
        sys.exit(f"No se pudo leer la base vieja: {exc}")
    with psycopg.connect(DATABASE_URL, row_factory=dict_row,
                         options=f"-c TimeZone={ZONA_HORARIA}") as conn:
        try:
            with conn.transaction(force_rollback=not args.aplicar):
                resumen = migrar(conn, clientes, unir)
        except ErrorNegocio as exc:
            sys.exit(f"No se guardó nada: {exc}")

    for f in resumen:
        cupo = f" · cupo {pesos(f['cupo'])}" if "cupo" in f else ""
        print(f"  {f['nombre'][:34]:<34} {pesos(f['saldo']):>11}  {f['cargos']:>3} cargos  {f['accion']}{cupo}")
    pasados = [f for f in resumen if "cupo" in f]
    print(f"\n{len(pasados)} clientes, {sum(f['cargos'] for f in pasados)} cargos, "
          f"{pesos(sum((f['saldo'] for f in pasados), Decimal(0)))} en total.")
    if omitidos:
        print("Omitidos: " + "; ".join(omitidos))
    print("Guardado." if args.aplicar else "Vista previa: no se guardó nada. Corre con --aplicar para guardar.")


if __name__ == "__main__":
    main()
