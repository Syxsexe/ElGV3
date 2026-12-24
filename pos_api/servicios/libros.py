"""pos_api/servicios/libros.py — Libro diario de ingresos y egresos.

Base de caja: cada renglón es plata que entró o salió, en la fecha en que se
movió. Una venta fiada no es ingreso hasta que se abona (se informa aparte,
como "vendido a crédito"). Un egreso anulado devuelve su plata en la fecha de
la anulación. Un cruce de cuentas (se le paga a alguien descontándole lo que
debe) aparece en los dos lados con método "Cruce de cuentas": no mueve plata,
pero el gasto y el abono quedan a la vista. Los traslados entre cajas y las
bases de los turnos no son ingresos ni egresos. Los ingresos y retiros
manuales de caja (el dueño saca plata o mete para vueltos) tampoco: van
aparte, fuera de los totales, para cuadrar con la caja.
"""
from datetime import date, datetime
from decimal import Decimal

from pos_api.servicios import excel
from pos_api.servicios.excel import FECHA, HORA, PESOS, BASE, NEGRITA, NOTA
from pos_api.servicios.reportes import _validar_rango

CRUCE = "Cruce de cuentas"
# Orden en que se muestran los tipos en los totales.
TIPOS = ["Venta", "Abono de crédito", "Gasto", "Pago a proveedor", "Anulación de egreso"]


def _en_rango(columna: str) -> str:
    return f"{columna} >= %(desde)s::date AND {columna} < %(hasta)s::date + 1"


# Cada parte: (fecha, tipo, documento, detalle, categoria, metodo, caja, ingreso, egreso).
# El tipo de un egreso: pago a proveedor si es de una compra, si no gasto.
_EGRESO_TIPO = "CASE WHEN e.compra_id IS NOT NULL THEN 'Pago a proveedor' ELSE 'Gasto' END"
_EGRESO_DOC = "CASE WHEN e.compra_id IS NOT NULL THEN 'Compra #' || co.numero ELSE 'Turno #' || s.numero END"
_EGRESO_DETALLE = "e.concepto || COALESCE(' · ' || COALESCE(te.nombre, tp.nombre), '')"
_EGRESO_JOINS = """
      JOIN sesiones_caja s ON s.id = e.sesion_id
      LEFT JOIN compras co ON co.id = e.compra_id
      LEFT JOIN terceros tp ON tp.id = co.proveedor_id
      LEFT JOIN terceros te ON te.id = e.tercero_id
      LEFT JOIN categorias_gasto cg ON cg.id = e.categoria_gasto_id"""

_MOVIMIENTOS = f"""
SELECT v.creada_en AS fecha, 'Venta' AS tipo, 'Venta #' || v.numero AS documento,
       COALESCE(t.nombre, cu.alias, 'Consumidor final') AS detalle, NULL AS categoria,
       mp.nombre AS metodo, cj.nombre AS caja, pv.monto AS ingreso, 0::numeric AS egreso
  FROM pagos_venta pv
  JOIN ventas v ON v.id = pv.venta_id
  JOIN metodos_pago mp ON mp.id = pv.metodo_pago_id
  JOIN cajas cj ON cj.id = mp.caja_id
  LEFT JOIN terceros t ON t.id = v.cliente_id
  LEFT JOIN cuenta_ventas cvp ON cvp.venta_id = v.id
  LEFT JOIN cuentas cu ON cu.id = COALESCE(cvp.cuenta_id, (SELECT c2.id FROM cuentas c2 WHERE c2.venta_id = v.id))
 WHERE {_en_rango('v.creada_en')}
UNION ALL
SELECT a.creado_en, 'Abono de crédito', COALESCE('Turno #' || s.numero, 'Gasto: ' || e.concepto),
       t.nombre || COALESCE(' · ' || a.notas, ''), NULL,
       COALESCE(mp.nombre, '{CRUCE}'), cj.nombre, a.monto, 0
  FROM abonos_credito a
  JOIN terceros t ON t.id = a.cliente_id
  LEFT JOIN sesiones_caja s ON s.id = a.sesion_id
  LEFT JOIN metodos_pago mp ON mp.id = a.metodo_pago_id
  LEFT JOIN cajas cj ON cj.id = mp.caja_id
  LEFT JOIN egresos e ON e.id = a.egreso_id
 WHERE {_en_rango('a.creado_en')}
UNION ALL
SELECT e.creado_en, {_EGRESO_TIPO}, {_EGRESO_DOC}, {_EGRESO_DETALLE}, cg.nombre,
       mp.nombre, cj.nombre, 0, pe.monto
  FROM pagos_egreso pe
  JOIN egresos e ON e.id = pe.egreso_id
  JOIN metodos_pago mp ON mp.id = pe.metodo_pago_id
  JOIN cajas cj ON cj.id = mp.caja_id {_EGRESO_JOINS}
 WHERE {_en_rango('e.creado_en')}
UNION ALL
SELECT e.creado_en, {_EGRESO_TIPO}, {_EGRESO_DOC}, {_EGRESO_DETALLE}, cg.nombre,
       '{CRUCE}', NULL, 0, x.cruzado
  FROM egresos e
  JOIN LATERAL (SELECT sum(monto) AS cruzado FROM abonos_credito WHERE egreso_id = e.id) x ON x.cruzado > 0 {_EGRESO_JOINS}
 WHERE {_en_rango('e.creado_en')}
UNION ALL
-- Anular devuelve lo pagado a sus cajas y deshace el cruce (en los dos lados).
SELECT an.creado_en, 'Anulación de egreso', {_EGRESO_DOC},
       {_EGRESO_DETALLE} || ' · anulado: ' || an.motivo, cg.nombre, mp.nombre, cj.nombre, 0, -pe.monto
  FROM anulaciones_egreso an
  JOIN egresos e ON e.id = an.egreso_id
  JOIN pagos_egreso pe ON pe.egreso_id = e.id
  JOIN metodos_pago mp ON mp.id = pe.metodo_pago_id
  JOIN cajas cj ON cj.id = mp.caja_id {_EGRESO_JOINS}
 WHERE {_en_rango('an.creado_en')}
UNION ALL
SELECT an.creado_en, 'Anulación de egreso', {_EGRESO_DOC},
       {_EGRESO_DETALLE} || ' · anulado: ' || an.motivo, cg.nombre, '{CRUCE}', NULL, -x.cruzado, -x.cruzado
  FROM anulaciones_egreso an
  JOIN egresos e ON e.id = an.egreso_id
  JOIN LATERAL (SELECT sum(monto) AS cruzado FROM abonos_credito WHERE egreso_id = e.id) x ON x.cruzado > 0 {_EGRESO_JOINS}
 WHERE {_en_rango('an.creado_en')}
"""

# Fuera del libro: plata que entra o sale de la caja sin ser venta ni gasto.
_CAJA = f"""
SELECT m.creado_en AS fecha, CASE m.tipo WHEN 'ingreso' THEN 'Ingreso de caja' ELSE 'Retiro de caja' END AS tipo,
       'Turno #' || s.numero AS documento, m.motivo AS detalle, cj.nombre AS caja,
       CASE m.tipo WHEN 'ingreso' THEN m.monto ELSE 0 END AS entra, CASE m.tipo WHEN 'retiro' THEN m.monto ELSE 0 END AS sale
  FROM movimientos_caja m
  JOIN sesiones_caja s ON s.id = m.sesion_id
  JOIN cajas cj ON cj.id = COALESCE(m.caja_destino_id, m.caja_origen_id)
 WHERE m.tipo IN ('ingreso', 'retiro') AND {_en_rango('m.creado_en')}
 ORDER BY m.creado_en
"""


def libro_diario(conn, desde: date, hasta: date) -> dict:
    _validar_rango(desde, hasta)
    rango = {"desde": desde, "hasta": hasta}
    movimientos = conn.execute(
        f"SELECT * FROM ({_MOVIMIENTOS}) m ORDER BY fecha, tipo, documento", rango).fetchall()

    por_dia: dict = {}
    por_tipo = {t: {"tipo": t, "ingresos": Decimal(0), "egresos": Decimal(0), "cantidad": 0} for t in TIPOS}
    for m in movimientos:
        dia = por_dia.setdefault(m["fecha"].date(), {"dia": m["fecha"].date(), "ingresos": Decimal(0), "egresos": Decimal(0)})
        dia["ingresos"] += m["ingreso"]
        dia["egresos"] += m["egreso"]
        t = por_tipo[m["tipo"]]
        t["ingresos"] += m["ingreso"]
        t["egresos"] += m["egreso"]
        t["cantidad"] += 1
    ingresos = sum((d["ingresos"] for d in por_dia.values()), Decimal(0))
    egresos = sum((d["egresos"] for d in por_dia.values()), Decimal(0))
    caja = conn.execute(_CAJA, rango).fetchall()
    fiado = conn.execute(f"SELECT COALESCE(sum(fiado), 0) AS fiado FROM v_ventas WHERE {_en_rango('creada_en')}",
                         rango).fetchone()["fiado"]
    return {
        "desde": desde, "hasta": hasta,
        "totales": {"ingresos": ingresos, "egresos": egresos, "neto": ingresos - egresos, "vendido_a_credito": fiado},
        "por_tipo": [t for t in por_tipo.values() if t["cantidad"]],
        "por_dia": [{**d, "neto": d["ingresos"] - d["egresos"]} for d in sorted(por_dia.values(), key=lambda d: d["dia"])],
        "movimientos": movimientos,
        "caja": {"movimientos": caja, "entra": sum((c["entra"] for c in caja), Decimal(0)),
                 "sale": sum((c["sale"] for c in caja), Decimal(0))},
    }


def excel_diario(libro: dict, negocio: str | None, ahora: datetime):
    """El libro diario en Excel: Resumen (por tipo y por día) y Movimientos con filtros."""
    wb = excel.libro()
    movs = libro["movimientos"]
    u = excel.hoja(wb, "Movimientos", [
        ("Fecha", 11), ("Hora", 7), ("Tipo", 18), ("Documento", 14), ("Detalle", 44), ("Categoría", 16),
        ("Método", 14), ("Caja", 10), ("Ingreso", 13), ("Egreso", 13)],
        [[m["fecha"].replace(tzinfo=None).date(), m["fecha"].replace(tzinfo=None).time(), m["tipo"], m["documento"],
          m["detalle"], m["categoria"], m["metodo"], m["caja"], float(m["ingreso"]), float(m["egreso"])] for m in movs],
        formatos={1: FECHA, 2: HORA, 9: PESOS, 10: PESOS})

    ws = wb["Resumen"]
    excel.titulo(ws, f"Libro diario de ingresos y egresos{' — ' + negocio if negocio else ''}",
                 f"Del {libro['desde']:%d/%m/%Y} al {libro['hasta']:%d/%m/%Y} · generado el {ahora:%d/%m/%Y %H:%M}")
    for k, (texto, formula) in enumerate([
            ("Ingresos", f"=SUM(Movimientos!I2:I{u})"), ("Egresos", f"=SUM(Movimientos!J2:J{u})"),
            ("Neto", "=B4-B5")], 4):
        ws.cell(k, 1, texto).font = NEGRITA
        c = ws.cell(k, 2, formula)
        c.number_format, c.font = PESOS, NEGRITA
    ws.cell(7, 1, "Vendido a crédito (no entra a caja)").font = BASE
    ws.cell(7, 2, float(libro["totales"]["vendido_a_credito"])).number_format = PESOS
    ws.cell(8, 1, "Ingresos / retiros manuales de caja (fuera del libro)").font = BASE
    ws.cell(8, 2, float(libro["caja"]["entra"])).number_format = PESOS
    ws.cell(8, 3, float(-libro["caja"]["sale"])).number_format = PESOS

    excel.encabezados(ws, 10, [("Tipo", 34), ("Movimientos", 14), ("Ingresos", 14), ("Egresos", 14)])
    tipos = [t["tipo"] for t in libro["por_tipo"]]
    for k, tipo in enumerate(tipos, 11):
        excel.poner(ws, k, 1, tipo)
        ws.cell(k, 2, f'=COUNTIF(Movimientos!C2:C{u},A{k})').font = BASE
        for j, col in ((3, "I"), (4, "J")):
            c = ws.cell(k, j, f"=SUMIFS(Movimientos!{col}2:{col}{u},Movimientos!C2:C{u},A{k})")
            c.number_format, c.font = PESOS, BASE

    r0 = 11 + len(tipos) + 2
    excel.encabezados(ws, r0, [("Día", 0), ("Movimientos", 0), ("Ingresos", 0), ("Egresos", 0), ("Neto", 12)])
    for k, d in enumerate(libro["por_dia"], r0 + 1):
        ws.cell(k, 1, d["dia"]).number_format = FECHA
        ws.cell(k, 2, f"=COUNTIF(Movimientos!A2:A{u},A{k})")
        ws.cell(k, 3, f"=SUMIFS(Movimientos!I2:I{u},Movimientos!A2:A{u},A{k})").number_format = PESOS
        ws.cell(k, 4, f"=SUMIFS(Movimientos!J2:J{u},Movimientos!A2:A{u},A{k})").number_format = PESOS
        ws.cell(k, 5, f"=C{k}-D{k}").number_format = PESOS
        for j in range(1, 6):
            ws.cell(k, j).font = BASE
    ws.cell(r0 + len(libro["por_dia"]) + 2, 1,
            "Base de caja: una venta fiada cuenta cuando se abona. Un egreso anulado resta en la fecha de la "
            "anulación. Los cruces de cuentas aparecen como ingreso y egreso a la vez. No incluye traslados entre "
            "cajas, las bases de los turnos ni los ingresos o retiros manuales de caja (hoja Caja).").font = NOTA
    excel.hoja(wb, "Caja", [("Fecha", 11), ("Hora", 7), ("Tipo", 16), ("Turno", 10), ("Motivo", 40), ("Caja", 10),
                            ("Entra", 13), ("Sale", 13)],
               [[c["fecha"].replace(tzinfo=None).date(), c["fecha"].replace(tzinfo=None).time(), c["tipo"], c["documento"],
                 c["detalle"], c["caja"], float(c["entra"]), float(c["sale"])] for c in libro["caja"]["movimientos"]],
               formatos={1: FECHA, 2: HORA, 7: PESOS, 8: PESOS})
    return wb
