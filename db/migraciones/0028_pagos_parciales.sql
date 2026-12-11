-- 0028_pagos_parciales.sql — Pagar una parte de una cuenta.
--
-- En una mesa cada quien puede pagar lo suyo: se marcan consumos (o parte de
-- una línea: 2 de 4 cervezas) y se cobran como una venta aparte; lo demás
-- sigue en la cuenta abierta. Esas ventas se ligan a su cuenta aquí. El cobro
-- final sigue igual (cuentas.venta_id): cierra la cuenta con lo que quede.
--
-- Al pagar una parte, los ítems pagados salen de la cuenta (como al cobrarla
-- toda): la línea baja su cantidad o se borra.

CREATE TABLE cuenta_ventas (
    venta_id   uuid PRIMARY KEY REFERENCES ventas,
    cuenta_id  uuid NOT NULL REFERENCES cuentas
);
COMMENT ON TABLE cuenta_ventas IS
    'Pagos parciales: ventas que cobraron parte de los consumos de una cuenta que siguió abierta. '
    'La venta que la cierra va en cuentas.venta_id.';
CREATE INDEX cuenta_ventas_cuenta ON cuenta_ventas (cuenta_id);

CREATE TRIGGER cuenta_ventas_solo_insercion
    BEFORE UPDATE OR DELETE ON cuenta_ventas
    FOR EACH ROW EXECUTE FUNCTION fn_solo_insercion();

-- Un pago parcial solo se registra mientras la cuenta está abierta.
CREATE FUNCTION fn_cuenta_ventas_cuenta_abierta() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM cuentas
                WHERE id = NEW.cuenta_id AND (venta_id IS NOT NULL OR cancelada_en IS NOT NULL)) THEN
        RAISE EXCEPTION 'La cuenta ya está cerrada: no admite pagos parciales'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER cuenta_ventas_cuenta_abierta
    BEFORE INSERT ON cuenta_ventas
    FOR EACH ROW EXECUTE FUNCTION fn_cuenta_ventas_cuenta_abierta();
