"""Libro diario de ingresos y egresos (base de caja) y exportar inventario a Excel."""
import io
from datetime import date, datetime, timedelta
from decimal import Decimal

import psycopg
from openpyxl import load_workbook
from psycopg.rows import dict_row

from db import migrar
from db.pruebas.ayudas import Fabrica
from pos_api.servicios import libros

HOY = date.today()


def test_que_entra_al_libro(base_nueva):
    """En una base propia, para que los totales no se mezclen con otras pruebas."""
    migrar.aplicar(base_nueva, verbose=False)
    with psycopg.connect(base_nueva, row_factory=dict_row, options="-c TimeZone=America/Bogota") as conn:
        f = Fabrica(conn)
        with conn.transaction():
            sid = f.turno(base_efectivo=100000)
            cliente = f.cliente(limite=50000)
            prod = f.producto(precio=10000)
            # Venta mixta: 6000 en efectivo y 4000 fiados.
            venta = f.venta(sid, [(prod, 1, 10000)], pagos=[("efectivo", 6000)], fiado=[(cliente, 4000)], cliente_id=cliente)
        with conn.transaction():
            cargo = conn.execute("SELECT id FROM cargos_credito WHERE venta_id = %s", (venta,)).fetchone()["id"]
            f.abono(cliente, [(cargo, 3000)], sesion_id=sid, metodo="nequi")
            f.gasto(sid, [("efectivo", 2000)], concepto="=HYPERLINK(\"http://x\",\"ver\")")  # texto, no fórmula
            compra = f.compra(f.proveedor(), [(prod, None, 1, 5000)])
            f.pago_compra(sid, compra, [("transferencia", 5000)])
            anulado = f.gasto(sid, [("efectivo", 1500)], concepto="Error")
            conn.execute("INSERT INTO anulaciones_egreso (egreso_id, sesion_id, usuario_id, motivo) VALUES (%s, %s, %s, 'mal')",
                         (anulado, sid, f.usuario()))
            # Cruce: se le paga 1000 al cliente descontándole lo que debe.
            cruce = f.gasto(sid, [], tercero_id=cliente, concepto="Ayuda en el torneo")
            f.abono(cliente, [(cargo, 1000)], egreso_id=cruce)
            efectivo, digital = f.caja("Efectivo"), f.caja("Digital")
            usuario = f.usuario()
            for tipo, origen, destino, monto in (("retiro", efectivo, None, 500), ("traslado", efectivo, digital, 700)):
                conn.execute("""INSERT INTO movimientos_caja (sesion_id, tipo, caja_origen_id, caja_destino_id, monto, motivo, usuario_id)
                                VALUES (%s, %s, %s, %s, %s, 'prueba', %s)""", (sid, tipo, origen, destino, monto, usuario))

        libro = libros.libro_diario(conn, HOY, HOY)
        t = libro["totales"]
        assert (t["ingresos"], t["egresos"], t["neto"], t["vendido_a_credito"]) == (10000, 8000, 2000, 4000)
        por_tipo = {x["tipo"]: (x["ingresos"], x["egresos"]) for x in libro["por_tipo"]}
        assert por_tipo == {"Venta": (6000, 0), "Abono de crédito": (4000, 0), "Gasto": (0, 4500),
                            "Pago a proveedor": (0, 5000), "Anulación de egreso": (0, -1500)}
        # El retiro va aparte: no es gasto del negocio.
        assert (libro["caja"]["entra"], libro["caja"]["sale"], len(libro["caja"]["movimientos"])) == (0, 500, 1)
        assert sum(1 for m in libro["movimientos"] if m["metodo"] == libros.CRUCE) == 2
        assert not any(m["tipo"].startswith("Traslado") for m in libro["movimientos"])
        # Libro + movimientos de caja cuadra con la caja (sin traslados; el cruce se anula).
        caja = conn.execute("SELECT sum(monto) AS neto FROM v_flujos_caja WHERE concepto NOT LIKE 'traslado%%'").fetchone()["neto"]
        assert t["neto"] + libro["caja"]["entra"] - libro["caja"]["sale"] == caja
        assert [d["neto"] for d in libro["por_dia"]] == [Decimal(2000)]

        wb = load_workbook(io.BytesIO(_guardar(libros.excel_diario(libro, "El G", datetime.now()))))
        assert wb.sheetnames == ["Resumen", "Movimientos", "Caja"]
        assert wb["Movimientos"].max_row == len(libro["movimientos"]) + 1
        celdas = [c for row in wb["Movimientos"].iter_rows() for c in row if isinstance(c.value, str) and "HYPERLINK" in c.value]
        assert celdas and all(c.data_type == "s" for c in celdas)


def _guardar(wb):
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()


def test_libro_por_la_api(api, sesion):
    admin, vendedor = sesion("admin"), sesion("vendedor")
    rango = {"desde": HOY.isoformat(), "hasta": HOY.isoformat()}
    assert api.get("/libros/diario", headers=vendedor, params=rango).status_code == 403
    r = api.get("/libros/diario", headers=admin, params=rango)
    assert r.status_code == 200 and set(r.json()["totales"]) == {"ingresos", "egresos", "neto", "vendido_a_credito"}
    malo = {"desde": HOY.isoformat(), "hasta": (HOY - timedelta(days=1)).isoformat()}
    assert api.get("/libros/diario", headers=admin, params=malo).status_code == 400
    r = api.get("/libros/diario.xlsx", headers=admin, params=rango)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert "attachment" in r.headers["content-disposition"]
    assert load_workbook(io.BytesIO(r.content)).sheetnames == ["Resumen", "Movimientos", "Caja"]


def test_exportar_inventario(api, sesion, bd, f):
    with bd.transaction():
        pid = f.producto(precio=5000, costo=2000, stock=3)
        # Un código con el separador GS1 que dejan algunos lectores de barras.
        bd.execute("UPDATE productos SET codigo = %s WHERE articulo_id = %s", ("77\x1d01", pid))
    assert api.get("/catalogo/exportar", headers=sesion("vendedor")).status_code == 403
    r = api.get("/catalogo/exportar", headers=sesion("admin"))
    assert r.status_code == 200, r.text
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Resumen", "Tienda", "Platos", "Combos", "Adicionales", "Insumos", "Servicios"]
    assert wb["Tienda"].max_row > 1 and wb["Tienda"]["A1"].value == "Producto"
    assert any(c.value == "7701" for c in wb["Tienda"]["C"])
    # Sin costo, el margen queda vacío (no 100 %).
    assert 'F2<>""' in wb["Tienda"]["G2"].value
