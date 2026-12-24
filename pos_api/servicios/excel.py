"""pos_api/servicios/excel.py — Ayudas para armar los archivos de Excel que se descargan.

Cada hoja de datos es una tabla de Excel (filtros en los encabezados), con la
primera fila y columna fijas. Los resúmenes usan fórmulas (COUNTIF, SUMIFS) que
Excel calcula al abrir el archivo.
"""
import io
from urllib.parse import quote

from fastapi import Response
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

FUENTE = "Arial"
NARANJA = "C2410C"
PESOS = '"$"#,##0;-"$"#,##0;"-"'
PESOS_FINO = '"$"#,##0.00##;-"$"#,##0.00##;"-"'
PORC = '0.0%;-0.0%;"-"'
CANT = "#,##0.###;-#,##0.###;0"
FECHA = "dd/mm/yyyy"
HORA = "hh:mm"
TIPO_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

BASE = Font(name=FUENTE, size=10)
NEGRITA = Font(name=FUENTE, size=10, bold=True)
NOTA = Font(name=FUENTE, size=9, italic=True, color="6B7280")
_CAB = Font(name=FUENTE, size=10, bold=True, color="FFFFFF")
_CAB_FONDO = PatternFill("solid", fgColor=NARANJA)
_ROJO = PatternFill("solid", fgColor="FDE2E2")
_AMBAR = PatternFill("solid", fgColor="FEF3C7")


def poner(ws, fila: int, columna: int, valor):
    """Escribe un valor de datos. El texto que escribió alguien (un concepto, un
    nombre) queda como texto aunque empiece con "=" (si no, Excel lo ejecutaría
    como fórmula) y sin los caracteres de control que Excel no admite (los dejan
    algunos lectores de códigos de barras)."""
    if isinstance(valor, str):
        valor = ILLEGAL_CHARACTERS_RE.sub("", valor)
    c = ws.cell(fila, columna, valor)
    if isinstance(valor, str):
        c.data_type = "s"
    c.font = BASE
    return c


def libro() -> Workbook:
    wb = Workbook()
    wb.active.title = "Resumen"
    wb.calculation.fullCalcOnLoad = True  # las fórmulas se calculan al abrir
    return wb


def encabezados(ws, fila: int, columnas: list[tuple[str, float]]) -> None:
    for j, (texto, ancho) in enumerate(columnas, 1):
        c = ws.cell(fila, j, texto)
        c.font, c.fill = _CAB, _CAB_FONDO
        c.alignment = Alignment(vertical="center", wrap_text=True)
        if ancho:
            ws.column_dimensions[get_column_letter(j)].width = max(ancho, ws.column_dimensions[get_column_letter(j)].width or 0)


def titulo(ws, texto: str, subtitulo: str) -> None:
    ws.sheet_view.showGridLines = False
    ws["A1"] = texto
    ws["A1"].font = Font(name=FUENTE, size=16, bold=True, color=NARANJA)
    ws["A2"] = subtitulo
    ws["A2"].font = Font(name=FUENTE, size=10, color="6B7280")


def hoja(wb: Workbook, nombre: str, columnas: list[tuple[str, float]], filas: list[list], *,
         formulas: dict | None = None, formatos: dict | None = None, estado_col: int | None = None) -> int:
    """Hoja de datos como tabla de Excel. formulas = {columna: lambda fila -> '=...'};
    formatos = {columna: number_format}; estado_col = columna con "Sin stock" /
    "Bajo mínimo" para colorear. Retorna la última fila con datos (≥ 2)."""
    ws = wb.create_sheet(nombre)
    encabezados(ws, 1, columnas)
    ws.row_dimensions[1].height = 32
    for i, fila in enumerate(filas, 2):
        for j, valor in enumerate(fila, 1):
            poner(ws, i, j, valor)
        for j, f in (formulas or {}).items():
            ws.cell(i, j, f(i)).font = BASE
        for j, formato in (formatos or {}).items():
            ws.cell(i, j).number_format = formato
    ultima = max(len(filas), 1) + 1
    tabla = Table(displayName="".join(ch for ch in nombre if ch.isalnum()),
                  ref=f"A1:{get_column_letter(len(columnas))}{ultima}")
    tabla.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=True)
    ws.add_table(tabla)
    ws.freeze_panes = "B2"
    if estado_col:
        col = get_column_letter(estado_col)
        rango = f"{col}2:{col}{ultima}"
        ws.conditional_formatting.add(rango, FormulaRule(formula=[f'{col}2="Sin stock"'], fill=_ROJO))
        ws.conditional_formatting.add(rango, FormulaRule(formula=[f'{col}2="Bajo mínimo"'], fill=_AMBAR))
    return ultima


def responder(wb: Workbook, nombre_archivo: str) -> Response:
    """El libro como descarga. El nombre va también codificado (tildes, ñ)."""
    salida = io.BytesIO()
    wb.save(salida)
    ascii_ = nombre_archivo.encode("ascii", "ignore").decode() or "archivo.xlsx"
    return Response(salida.getvalue(), media_type=TIPO_XLSX, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_}\"; filename*=UTF-8''{quote(nombre_archivo)}"})
