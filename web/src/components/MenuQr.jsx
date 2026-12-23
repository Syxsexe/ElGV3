// QR del menú: un botón que lo muestra en grande para que el cliente lo
// escanee, y el editor de Configuración para cambiar la imagen.
import { useEffect, useState } from "react";
import { api } from "../api";
import Modal, { ErrorBanner } from "./Modal";

const LADO_MAX = 1000; // px: de sobra para escanear y liviano para la base
const MAX_CARACTERES = 1_350_000; // ~1 MB en base64, el límite de la API

// La imagen elegida, achicada a LADO_MAX y como data URL (PNG; JPG si pesa demasiado).
function prepararImagen(archivo) {
  return new Promise((resolver, rechazar) => {
    const url = URL.createObjectURL(archivo);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      const escala = Math.min(1, LADO_MAX / Math.max(img.naturalWidth, img.naturalHeight));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(img.naturalWidth * escala);
      canvas.height = Math.round(img.naturalHeight * escala);
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#fff"; // una imagen con transparencia no queda sobre negro
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      let datos = canvas.toDataURL("image/png");
      if (datos.length > MAX_CARACTERES) datos = canvas.toDataURL("image/jpeg", 0.85);
      if (datos.length > MAX_CARACTERES) rechazar(new Error("La imagen es demasiado pesada: usa una más sencilla."));
      else resolver(datos);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      rechazar(new Error("No se pudo leer el archivo: elige una imagen (PNG o JPG)."));
    };
    img.src = url;
  });
}

function VerMenu({ onClose }) {
  const [imagen, setImagen] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let vigente = true;
    api.menuQr().then((r) => vigente && setImagen(r.imagen)).catch((err) => vigente && setError(err.message));
    return () => { vigente = false; };
  }, []);

  return (
    <Modal titulo="Menú" onClose={onClose} ancho={720}>
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 14 }}>
        <ErrorBanner mensaje={error} />
        {!imagen && !error && <span className="muted">Cargando…</span>}
        {imagen && (
          <img src={imagen} alt="Código QR del menú"
            style={{ maxWidth: "100%", maxHeight: "70vh", objectFit: "contain", background: "#fff", borderRadius: 12 }} />
        )}
        <span style={{ fontSize: 18, fontWeight: 600 }}>Escanea para ver el menú</span>
        <button type="button" className="btn btn-p" onClick={onClose}>Cerrar</button>
      </div>
    </Modal>
  );
}

// Solo aparece si el negocio tiene imagen del menú.
export function BotonMenuQr() {
  const [hay, setHay] = useState(false);
  const [abierto, setAbierto] = useState(false);

  useEffect(() => {
    let vigente = true;
    api.empresa().then((e) => vigente && setHay(Boolean(e?.tiene_menu_qr))).catch(() => {});
    return () => { vigente = false; };
  }, []);

  if (!hay) return null;
  return (
    <>
      <button type="button" className="btn btn-s" onClick={() => setAbierto(true)} title="Mostrar el QR del menú al cliente">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"
          strokeLinejoin="round" aria-hidden="true">
          <path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h3v3h-3zM20 14v.01M14 20h.01M17 20h4v-3" />
        </svg>
        Menú
      </button>
      {abierto && <VerMenu onClose={() => setAbierto(false)} />}
    </>
  );
}

// Configuración: ver, cambiar o quitar la imagen. Se guarda al elegirla.
export function EditorMenuQr() {
  const [imagen, setImagen] = useState(undefined); // undefined = cargando; null = no hay
  const [actualizado, setActualizado] = useState(null);
  const [error, setError] = useState("");
  const [ocupado, setOcupado] = useState(false);

  useEffect(() => {
    api.menuQr()
      .then((r) => { setImagen(r.imagen); setActualizado(r.actualizado); })
      .catch((err) => (err.status === 404 ? setImagen(null) : setError(err.message)));
  }, []);

  const elegir = async (e) => {
    const archivo = e.target.files?.[0];
    e.target.value = ""; // permite volver a elegir el mismo archivo
    if (!archivo) return;
    setError("");
    setOcupado(true);
    try {
      const r = await api.subirMenuQr(await prepararImagen(archivo));
      setImagen(r.imagen);
      setActualizado(r.actualizado);
    } catch (err) {
      setError(err.message);
    } finally {
      setOcupado(false);
    }
  };

  const quitar = async () => {
    setError("");
    setOcupado(true);
    try {
      await api.quitarMenuQr();
      setImagen(null);
      setActualizado(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setOcupado(false);
    }
  };

  return (
    <section className="card" style={{ padding: 20, display: "flex", flexDirection: "column", gap: 12, maxWidth: 640 }}>
      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        <h2 style={{ fontSize: 18 }}>Menú (QR)</h2>
        <span className="muted" style={{ fontSize: 13 }}>
          Se muestra con el botón "Menú" en Cuentas y Nueva venta. Cámbiala cuando cambie el menú.
        </span>
      </div>
      {imagen === undefined && !error && <span className="muted">Cargando…</span>}
      {imagen === null && <span className="muted">Todavía no hay imagen: el botón "Menú" no aparece.</span>}
      {imagen && (
        <div style={{ display: "flex", gap: 14, alignItems: "flex-end", flexWrap: "wrap" }}>
          <img src={imagen} alt="QR del menú actual" style={{ width: 160, height: 160, objectFit: "contain", background: "#fff",
            border: "1px solid var(--border-2)", borderRadius: 10 }} />
          {actualizado && (
            <span className="muted" style={{ fontSize: 13 }}>
              Actualizada el {new Date(actualizado).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" })}
            </span>
          )}
        </div>
      )}
      <ErrorBanner mensaje={error} />
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
        <label className="btn btn-p" style={{ cursor: ocupado ? "default" : "pointer", opacity: ocupado ? 0.6 : 1 }}>
          {ocupado ? "Guardando…" : imagen ? "Cambiar imagen" : "Subir imagen"}
          <input type="file" accept="image/png,image/jpeg,image/webp" onChange={elegir} disabled={ocupado}
            style={{ position: "absolute", width: 1, height: 1, opacity: 0, overflow: "hidden" }} />
        </label>
        {imagen && <button type="button" className="btn btn-d" onClick={quitar} disabled={ocupado}>Quitar</button>}
      </div>
    </section>
  );
}
