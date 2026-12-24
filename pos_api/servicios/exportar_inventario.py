"""pos_api/servicios/exportar_inventario.py — El inventario completo en un Excel.

Hojas: Resumen (por hoja y la tienda por categoría), Tienda, Platos, Combos,
Adicionales, Insumos y Servicios. Incluye costos y márgenes: lo descarga quien
puede ver el inventario.
"""
from datetime import datetime

from pos_api.servicios import excel
from pos_api.servicios.excel import CANT, PESOS, PESOS_FINO, PORC, BASE, NEGRITA, NOTA, poner

_ARTICULOS = """
    SELECT va.tipo, va.nombre, va.activo, va.precio_venta, va.categoria, va.categoria_tipo, va.impuesto, va.codigo,
           va.precio_costo, va.stock, va.stock_minimo, va.tiene_receta, va.costo, va.alcanza, va.costo_max,
           va.bloqueo, va.tiene_toppings, va.es_topping, va.toppings_incluidos, va.adicional_cantidad,
           i.nombre AS adicional_insumo, u.simbolo AS adicional_unidad,
           (SELECT string_agg(g.nombre || ': ' || (SELECT string_agg(p.nombre, ' / ' ORDER BY p.nombre)
                                                    FROM combo_opciones o JOIN articulos p ON p.id = o.producto_id
                                                   WHERE o.grupo_id = g.id), ' | ' ORDER BY g.nombre)
              FROM combo_grupos g WHERE g.combo_id = va.id) AS opciones,
           (SELECT string_agg(trim_scale(cp.cantidad) || ' × ' || p.nombre, ', ' ORDER BY p.nombre)
              FROM combo_productos cp JOIN articulos p ON p.id = cp.producto_id WHERE cp.combo_id = va.id) AS incluye
      FROM v_articulos va
      LEFT JOIN adicionales ad ON ad.articulo_id = va.id
      LEFT JOIN insumos i ON i.id = ad.insumo_id
      LEFT JOIN unidades_medida u ON u.id = i.unidad_medida_id
     ORDER BY va.categoria, va.nombre
"""
_INSUMOS = """SELECT nombre, activo, unidad, costo, stock, stock_minimo, es_preparacion, rendimiento
                FROM v_insumos ORDER BY nombre"""


def _si_no(valor) -> str:
    return "Sí" if valor else "No"


def _n(valor):
    """Decimal → float para Excel (None se queda vacío)."""
    return float(valor) if valor is not None else None


def generar(conn, ahora: datetime):
    arts = conn.execute(_ARTICULOS).fetchall()
    ins = conn.execute(_INSUMOS).fetchall()
    wb = excel.libro()
    ultimas = {}

    tienda = [a for a in arts if a["tipo"] == "producto" and a["categoria_tipo"] == "tienda"]
    ultimas["Tienda"] = excel.hoja(wb, "Tienda", [
        ("Producto", 38), ("Categoría", 16), ("Código", 14), ("Activo", 8), ("Precio venta", 13), ("Costo", 12),
        ("Margen", 9), ("Stock", 9), ("Stock mínimo", 10), ("Estado", 12), ("Valor al costo", 14),
        ("Valor a precio de venta", 15), ("Impuesto", 11)],
        [[a["nombre"], a["categoria"], a["codigo"], _si_no(a["activo"]), _n(a["precio_venta"]), _n(a["precio_costo"]),
          None, _n(a["stock"]), _n(a["stock_minimo"]), None, None, None, a["impuesto"]] for a in tienda],
        formulas={7: lambda i: f'=IF(AND(E{i}>0,F{i}<>""),(E{i}-F{i})/E{i},"")',
                  10: lambda i: f'=IF(H{i}<=0,"Sin stock",IF(AND(I{i}>0,H{i}<=I{i}),"Bajo mínimo","OK"))',
                  11: lambda i: f"=MAX(H{i},0)*F{i}", 12: lambda i: f"=MAX(H{i},0)*E{i}"},
        formatos={5: PESOS, 6: PESOS, 7: PORC, 8: CANT, 9: CANT, 11: PESOS, 12: PESOS}, estado_col=10)

    platos = [a for a in arts if a["tipo"] == "producto" and a["categoria_tipo"] == "cocina"]
    ultimas["Platos"] = excel.hoja(wb, "Platos", [
        ("Plato", 34), ("Categoría", 16), ("Activo", 8), ("Precio venta", 13), ("Costo de la receta", 13),
        ("Margen", 9), ("Alcanza para (platos)", 12), ("Tiene receta", 10), ("Acepta toppings", 11),
        ("Toppings incluidos", 11)],
        [[a["nombre"], a["categoria"], _si_no(a["activo"]), _n(a["precio_venta"]), _n(a["costo"]), None,
          _n(a["alcanza"]), _si_no(a["tiene_receta"]), _si_no(a["tiene_toppings"]), a["toppings_incluidos"]]
         for a in platos],
        formulas={6: lambda i: f'=IF(AND(D{i}>0,E{i}<>""),(D{i}-E{i})/D{i},"")'},
        formatos={4: PESOS, 5: PESOS, 6: PORC, 7: CANT})

    combos = [a for a in arts if a["tipo"] == "combo"]
    ultimas["Combos"] = excel.hoja(wb, "Combos", [
        ("Combo", 30), ("Activo", 8), ("Precio venta", 13), ("Incluye fijo", 34), ("Opciones para elegir", 60),
        ("Costo máximo", 12), ("Margen mínimo", 10), ("Alcanza para", 10), ("Aviso", 30)],
        [[a["nombre"], _si_no(a["activo"]), _n(a["precio_venta"]), a["incluye"], a["opciones"],
          _n(a["costo_max"] if a["costo_max"] is not None else a["costo"]), None, _n(a["alcanza"]), a["bloqueo"]]
         for a in combos],
        formulas={7: lambda i: f'=IF(AND(C{i}>0,F{i}<>""),(C{i}-F{i})/C{i},"")'},
        formatos={3: PESOS, 6: PESOS, 7: PORC, 8: CANT})

    adic = [a for a in arts if a["tipo"] == "adicional"]
    ultimas["Adicionales"] = excel.hoja(wb, "Adicionales", [
        ("Adicional", 30), ("Activo", 8), ("Precio", 12), ("Insumo que gasta", 26), ("Cantidad", 10), ("Unidad", 8),
        ("Costo", 11), ("Margen", 9), ("Es topping de un plato", 12)],
        [[a["nombre"], _si_no(a["activo"]), _n(a["precio_venta"]), a["adicional_insumo"], _n(a["adicional_cantidad"]),
          a["adicional_unidad"], _n(a["costo"]), None, _si_no(a["es_topping"])] for a in adic],
        formulas={8: lambda i: f'=IF(AND(C{i}>0,G{i}<>""),(C{i}-G{i})/C{i},"")'},
        formatos={3: PESOS, 5: CANT, 7: PESOS, 8: PORC})

    ultimas["Insumos"] = excel.hoja(wb, "Insumos", [
        ("Insumo", 32), ("Tipo", 12), ("Activo", 8), ("Unidad", 8), ("Costo por unidad", 13), ("Stock", 11),
        ("Stock mínimo", 11), ("Estado", 12), ("Valor al costo", 14), ("Rinde (preparación)", 12)],
        [[x["nombre"], "Preparación" if x["es_preparacion"] else "Insumo", _si_no(x["activo"]), x["unidad"],
          _n(x["costo"]), _n(x["stock"]), _n(x["stock_minimo"]), None, None, _n(x["rendimiento"])] for x in ins],
        formulas={8: lambda i: f'=IF(F{i}<=0,"Sin stock",IF(AND(G{i}>0,F{i}<=G{i}),"Bajo mínimo","OK"))',
                  9: lambda i: f"=MAX(F{i},0)*E{i}"},
        formatos={5: PESOS_FINO, 6: CANT, 7: CANT, 9: PESOS, 10: CANT}, estado_col=8)

    serv = [a for a in arts if a["tipo"] == "servicio"]
    ultimas["Servicios"] = excel.hoja(wb, "Servicios", [("Servicio", 30), ("Categoría", 16), ("Activo", 8), ("Precio", 12)],
                                      [[a["nombre"], a["categoria"], _si_no(a["activo"]), _n(a["precio_venta"])] for a in serv],
                                      formatos={4: PESOS})

    _resumen(wb["Resumen"], ultimas, sorted({a["categoria"] for a in tienda}), ahora)
    return wb


def _resumen(ws, ultimas: dict, categorias: list[str], ahora: datetime) -> None:
    excel.titulo(ws, "Inventario", f"Datos del sistema al {ahora:%d/%m/%Y %H:%M} · cada hoja tiene filtros en los encabezados")
    excel.encabezados(ws, 4, [("Hoja", 22), ("Artículos", 11), ("Activos", 11), ("Sin stock", 11), ("Bajo mínimo", 12),
                              ("Valor al costo", 16), ("Valor a precio de venta", 20)])
    filas = [("Tienda", "D", "J", "K", "L"), ("Insumos", "C", "H", "I", None), ("Platos", "C", None, None, None),
             ("Combos", "B", None, None, None), ("Adicionales", "B", None, None, None), ("Servicios", "C", None, None, None)]
    for k, (nombre, activo, estado, valor, venta) in enumerate(filas, 5):
        u = ultimas[nombre]
        ws.cell(k, 1, nombre)
        ws.cell(k, 2, f"=COUNTA({nombre}!A2:A{u})")
        ws.cell(k, 3, f'=COUNTIF({nombre}!{activo}2:{activo}{u},"Sí")')
        if estado:
            ws.cell(k, 4, f'=COUNTIF({nombre}!{estado}2:{estado}{u},"Sin stock")')
            ws.cell(k, 5, f'=COUNTIF({nombre}!{estado}2:{estado}{u},"Bajo mínimo")')
        if valor:
            ws.cell(k, 6, f"=SUM({nombre}!{valor}2:{valor}{u})").number_format = PESOS
        if venta:
            ws.cell(k, 7, f"=SUM({nombre}!{venta}2:{venta}{u})").number_format = PESOS
        for j in range(1, 8):
            ws.cell(k, j).font = BASE
    tot = 5 + len(filas)
    ws.cell(tot, 1, "Total").font = NEGRITA
    for col in "BCDEFG":
        c = ws[f"{col}{tot}"]
        c.value = f"=SUM({col}5:{col}{tot - 1})"
        c.font = NEGRITA
        c.number_format = PESOS if col in "FG" else "0"

    r0 = tot + 3
    ws.cell(r0 - 1, 1, "Tienda por categoría").font = NEGRITA
    excel.encabezados(ws, r0, [("Categoría", 0), ("Productos", 0), ("Unidades en stock", 0), ("Sin stock", 0),
                               ("Valor al costo", 0), ("Valor a precio de venta", 0)])
    u = ultimas["Tienda"]
    for k, cat in enumerate(categorias, r0 + 1):
        poner(ws, k, 1, cat)
        ws.cell(k, 2, f"=COUNTIF(Tienda!B2:B{u},A{k})")
        ws.cell(k, 3, f'=SUMIFS(Tienda!H2:H{u},Tienda!B2:B{u},A{k},Tienda!H2:H{u},">0")').number_format = CANT
        ws.cell(k, 4, f'=COUNTIFS(Tienda!B2:B{u},A{k},Tienda!J2:J{u},"Sin stock")')
        ws.cell(k, 5, f"=SUMIFS(Tienda!K2:K{u},Tienda!B2:B{u},A{k})").number_format = PESOS
        ws.cell(k, 6, f"=SUMIFS(Tienda!L2:L{u},Tienda!B2:B{u},A{k})").number_format = PESOS
        for j in range(1, 7):
            ws.cell(k, j).font = BASE
    ws.cell(r0 + len(categorias) + 2, 1,
            "Notas: el valor del inventario no cuenta stock negativo. Margen = (precio − costo) ÷ precio. En combos se "
            "usa el costo de la opción más cara. Los platos no tienen stock propio: 'Alcanza para' sale de los insumos "
            "de su receta.").font = NOTA
