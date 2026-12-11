-- 0027_costo_compra.sql — El costo por unidad de una compra admite 10 decimales.
--
-- En la pantalla de compras se escribe cuánto llegó y cuánto se pagó, y el
-- costo por unidad sale de dividir: $10.000 por 3.000 g = 3,3333… $/g. Con 4
-- decimales la línea sumaba $9.999,90 y la compra no cuadraba con lo pagado;
-- con 10, cantidad × costo redondeado a centavos vuelve a dar lo escrito.
-- El último costo que se copia a insumos (4 decimales) y productos (2) se
-- sigue redondeando a la precisión de cada uno.
--
-- v_compras usa la columna: se borra y se crea igual (Postgres no deja cambiar
-- el tipo de una columna que usa una vista). Nadie más depende de v_compras.

DROP VIEW v_compras;

ALTER TABLE compra_lineas ALTER COLUMN costo_unit TYPE numeric(24,10);
COMMENT ON COLUMN compra_lineas.costo_unit IS
    'Costo pagado por unidad, impuestos incluidos. 10 decimales: sale de total pagado ÷ cantidad.';

CREATE VIEW v_compras AS
SELECT co.*,
       l.total,
       l.base,
       l.total - l.base                       AS impuestos,
       COALESCE(pg.pagado, 0)                 AS pagado,
       l.total - COALESCE(pg.pagado, 0)       AS pendiente
  FROM compras co
  CROSS JOIN LATERAL (
        SELECT COALESCE(round(sum(cl.cantidad * cl.costo_unit), 2), 0) AS total,
               COALESCE(round(sum(cl.cantidad * cl.costo_unit / (1 + COALESCE(i.tarifa, 0) / 100)), 2), 0) AS base
          FROM compra_lineas cl
          LEFT JOIN impuestos i ON i.id = cl.impuesto_id
         WHERE cl.compra_id = co.id) l
  CROSS JOIN LATERAL (
        SELECT sum(ve.monto) AS pagado FROM v_egresos ve
         WHERE ve.compra_id = co.id AND NOT ve.anulado) pg;
COMMENT ON VIEW v_compras IS 'costo_unit incluye impuestos: la base se saca hacia atrás. pendiente = cuenta por pagar.';
