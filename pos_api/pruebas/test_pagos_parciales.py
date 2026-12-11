"""Pagar una parte de una cuenta: cada quien lo suyo, el resto sigue abierta."""
import uuid

import pytest


@pytest.fixture
def cuenta(api, sesion, bd, f):
    """Una cuenta con 4 cervezas ($6.000) y 1 papas ($4.000), de tienda."""
    h = sesion("vendedor")
    with bd.transaction():
        cerveza, papas = str(f.producto(precio=6000)), str(f.producto(precio=4000))
    c = api.post("/cuentas", headers=h, json={"alias": f"Mesa {uuid.uuid4().hex[:4]}"}).json()
    api.post(f"/cuentas/{c['id']}/items", headers=h, json={"articulo_id": cerveza, "cantidad": 4})
    c = api.post(f"/cuentas/{c['id']}/items", headers=h, json={"articulo_id": papas}).json()
    return h, c


def _pagar(api, h, turno, f, cuenta, partes, monto):
    return api.post(f"/cuentas/{cuenta['id']}/cobrar-parte", headers=h, json={
        "sesion_id": str(turno), "partes": partes,
        "pagos": [{"metodo_pago_id": str(f.metodo("efectivo")), "monto": monto}]})


def test_cada_quien_paga_lo_suyo(api, bd, f, turno, cuenta):
    h, c = cuenta
    cerveza, papas = c["items"]

    r = _pagar(api, h, turno, f, c, [{"cuenta_item_id": cerveza["id"], "cantidad": 2}], 12000)
    assert r.status_code == 201, r.text
    venta, abierta = r.json()["venta"], r.json()["cuenta"]
    assert (venta["total"], venta["cuenta_numero"], [(l["cantidad"], l["precio_unit"]) for l in venta["lineas"]]) == (
        12000, c["numero"], [(2, 6000)])
    # Sigue abierta con lo que falta y recuerda el pago.
    assert (abierta["estado"], abierta["total"]) == ("abierta", 16000)
    assert [(i["id"], i["cantidad"]) for i in abierta["items"]] == [(cerveza["id"], 2), (papas["id"], 1)]
    assert [(p["numero"], p["total"]) for p in abierta["pagos_parciales"]] == [(venta["numero"], 12000)]
    assert "Cobró una parte de la cuenta" in bd.execute(
        "SELECT detalle FROM auditoria WHERE entidad_id = %s ORDER BY id DESC LIMIT 1", (c["id"],)).fetchone()["detalle"]
    # El ticket de la venta parcial dice de qué cuenta viene.
    assert api.get(f"/ventas/{venta['id']}", headers=h).json()["cuenta_numero"] == c["numero"]

    # Pagar todo lo que queda es el cobro normal: la cuenta se cierra.
    r = _pagar(api, h, turno, f, abierta, [{"cuenta_item_id": cerveza["id"], "cantidad": 2},
                                           {"cuenta_item_id": papas["id"], "cantidad": 1}], 16000)
    assert r.status_code == 201, r.text
    assert r.json()["cuenta"] is None
    cerrada = api.get(f"/cuentas/{c['id']}", headers=h).json()
    assert (cerrada["estado"], cerrada["venta_numero"], len(cerrada["pagos_parciales"])) == (
        "cobrada", r.json()["venta"]["numero"], 1)


def test_lo_marcado_debe_estar_en_la_cuenta(api, f, turno, cuenta):
    h, c = cuenta
    cerveza = c["items"][0]
    casos = [
        ([{"cuenta_item_id": cerveza["id"], "cantidad": 5}], 30000, "De "),
        ([{"cuenta_item_id": str(uuid.uuid4()), "cantidad": 1}], 6000, "ya no está en la cuenta"),
        ([{"cuenta_item_id": cerveza["id"], "cantidad": 1}, {"cuenta_item_id": cerveza["id"], "cantidad": 1}], 12000,
         "marcado dos veces"),
        ([{"cuenta_item_id": cerveza["id"], "cantidad": 1}], 5000, "el total es $6.000"),
    ]
    for partes, monto, mensaje in casos:
        r = _pagar(api, h, turno, f, c, partes, monto)
        assert r.status_code == 400 and mensaje in r.json()["detail"], (partes, r.text)
    # Nada cambió.
    assert [(i["cantidad"]) for i in api.get(f"/cuentas/{c['id']}", headers=h).json()["items"]] == [4, 1]


def test_lo_de_cocina_se_paga_despues_de_mandarlo(api, sesion, bd, f, turno):
    h = sesion("vendedor")
    with bd.transaction():
        hamburguesa = str(f.producto(precio=15000, tipo_categoria="cocina"))
        gaseosa = str(f.producto(precio=3000))
    c = api.post("/cuentas", headers=h, json={"alias": "Cocina"}).json()
    api.post(f"/cuentas/{c['id']}/items", headers=h, json={"articulo_id": hamburguesa, "cantidad": 3})
    c = api.post(f"/cuentas/{c['id']}/items", headers=h, json={"articulo_id": gaseosa}).json()
    ham = c["items"][0]

    r = _pagar(api, h, turno, f, c, [{"cuenta_item_id": ham["id"], "cantidad": 1}], 15000)
    assert r.status_code == 400 and "sin mandar a cocina" in r.json()["detail"]
    api.post(f"/cuentas/{c['id']}/comandas", headers=h, json={"items": [{"cuenta_item_id": ham["id"], "cantidad": 2}]})
    # Se pagan las 2 ya mandadas; la tercera sigue pendiente para cocina.
    r = _pagar(api, h, turno, f, c, [{"cuenta_item_id": ham["id"], "cantidad": 2}], 30000)
    assert r.status_code == 201, r.text
    queda = r.json()["cuenta"]["items"][0]
    assert (queda["cantidad"], queda["enviado"]) == (1, 0)
    # Lo de tienda se paga sin comanda.
    gas = r.json()["cuenta"]["items"][1]
    assert _pagar(api, h, turno, f, c, [{"cuenta_item_id": gas["id"], "cantidad": 1}], 3000).status_code == 201


def test_la_parte_no_va_a_nombre_del_cliente_de_la_cuenta(api, sesion, bd, f, turno):
    """Paga otro de la mesa: la venta parcial no queda a nombre del dueño de la cuenta."""
    h = sesion("vendedor")
    juan = f.cliente(limite=100000)
    with bd.transaction():
        cerveza = str(f.producto(precio=6000))
    c = api.post("/cuentas", headers=h, json={"cliente_id": str(juan)}).json()
    c = api.post(f"/cuentas/{c['id']}/items", headers=h, json={"articulo_id": cerveza, "cantidad": 3}).json()
    r = _pagar(api, h, turno, f, c, [{"cuenta_item_id": c["items"][0]["id"], "cantidad": 1}], 6000)
    assert r.status_code == 201 and r.json()["venta"]["cliente_id"] is None
