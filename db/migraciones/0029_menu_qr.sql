-- 0029_menu_qr.sql — Imagen del QR del menú.
--
-- El local muestra un QR que lleva al menú; el POS lo enseña en pantalla
-- (Cuentas, Nueva venta) y se cambia en Configuración cuando cambia el menú.
-- Va en la base, con el negocio, para que entre en el respaldo nocturno.

ALTER TABLE empresa
    ADD COLUMN menu_qr             bytea,
    ADD COLUMN menu_qr_tipo        text,
    ADD COLUMN menu_qr_actualizado timestamptz,
    ADD CONSTRAINT empresa_menu_qr_completo
        CHECK ((menu_qr IS NULL) = (menu_qr_tipo IS NULL) AND (menu_qr IS NULL) = (menu_qr_actualizado IS NULL)),
    ADD CONSTRAINT empresa_menu_qr_tipo
        CHECK (menu_qr_tipo IN ('image/png', 'image/jpeg', 'image/webp')),
    ADD CONSTRAINT empresa_menu_qr_tamano
        CHECK (octet_length(menu_qr) <= 1048576);
COMMENT ON COLUMN empresa.menu_qr IS 'Imagen del QR del menú (≤ 1 MB). NULL = no hay.';
