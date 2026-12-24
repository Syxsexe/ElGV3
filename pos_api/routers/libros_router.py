"""pos_api/routers/libros_router.py — Libro diario de ingresos y egresos (reportes.ver)."""
from datetime import date

from fastapi import APIRouter, Depends

from pos_api.db import transaccion
from pos_api.seguridad import Usuario, requiere_permiso
from pos_api.servicios import excel, libros
from pos_api.servicios.configuracion import obtener_empresa

router = APIRouter(prefix="/libros", tags=["libros"])
lector = requiere_permiso("reportes.ver")


@router.get("/diario")
def get_diario(desde: date, hasta: date, _: Usuario = Depends(lector)):
    with transaccion() as conn:
        return libros.libro_diario(conn, desde, hasta)


@router.get("/diario.xlsx")
def get_diario_excel(desde: date, hasta: date, _: Usuario = Depends(lector)):
    with transaccion() as conn:
        libro = libros.libro_diario(conn, desde, hasta)
        empresa = obtener_empresa(conn)
        ahora = conn.execute("SELECT now() AS ahora").fetchone()["ahora"]
    wb = libros.excel_diario(libro, empresa["nombre"] if empresa else None, ahora)
    return excel.responder(wb, f"Libro diario {desde:%Y-%m-%d} a {hasta:%Y-%m-%d}.xlsx")
