"""QR del menú: lo ve cualquiera con sesión; subirlo o quitarlo exige configuracion.editar."""
import base64

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 32


def _url(tipo, datos):
    return f"data:{tipo};base64,{base64.b64encode(datos).decode()}"


def _con_empresa(bd, f):
    if bd.execute("SELECT count(*) AS n FROM empresa").fetchone()["n"] == 0:
        bd.execute("INSERT INTO empresa (tercero_id) VALUES (%s)", (f.tercero("El G", documento="900123457"),))


def test_subir_ver_reemplazar_quitar(api, sesion, bd, f):
    _con_empresa(bd, f)
    admin, vendedor = sesion("admin"), sesion("vendedor")
    api.delete("/config/menu-qr", headers=admin)
    assert api.get("/config/menu-qr", headers=vendedor).status_code == 404
    assert api.get("/config/empresa", headers=vendedor).json()["tiene_menu_qr"] is False

    r = api.put("/config/menu-qr", headers=admin, json={"imagen": _url("image/png", PNG)})
    assert r.status_code == 200, r.text
    assert r.json()["imagen"] == _url("image/png", PNG)
    empresa = api.get("/config/empresa", headers=vendedor).json()
    assert empresa["tiene_menu_qr"] is True and empresa["menu_qr_actualizado"]
    assert api.get("/config/menu-qr", headers=vendedor).json()["imagen"] == _url("image/png", PNG)
    assert "Cambió la imagen del menú" in bd.execute(
        "SELECT detalle FROM auditoria ORDER BY id DESC LIMIT 1").fetchone()["detalle"]

    assert api.put("/config/menu-qr", headers=admin, json={"imagen": _url("image/webp", WEBP)}).status_code == 200
    assert api.get("/config/menu-qr", headers=vendedor).json()["imagen"].startswith("data:image/webp;")

    assert api.delete("/config/menu-qr", headers=admin).status_code == 204
    assert api.get("/config/menu-qr", headers=vendedor).status_code == 404
    assert api.delete("/config/menu-qr", headers=admin).status_code == 204  # quitar lo que no hay no falla


def test_solo_quien_configura(api, sesion, bd, f):
    _con_empresa(bd, f)
    vendedor = sesion("vendedor")
    assert api.put("/config/menu-qr", headers=vendedor, json={"imagen": _url("image/png", PNG)}).status_code == 403
    assert api.delete("/config/menu-qr", headers=vendedor).status_code == 403


def test_imagenes_invalidas(api, sesion, bd, f):
    _con_empresa(bd, f)
    admin = sesion("admin")
    casos = [
        (_url("image/gif", b"GIF89a"), "PNG, JPG o WebP"),
        ("data:image/png;base64,esto no es base64!", "dañada"),
        (_url("image/png", b"<svg>no soy png</svg>"), "no es una imagen"),
        (_url("image/webp", b"RIFF\x00\x00\x00\x00WAVE"), "no es una imagen"),
        (_url("image/png", PNG + b"\x00" * (1024 * 1024)), "más de 1 MB"),
    ]
    for imagen, mensaje in casos:
        r = api.put("/config/menu-qr", headers=admin, json={"imagen": imagen})
        assert r.status_code == 400 and mensaje in r.json()["detail"], (mensaje, r.text)
