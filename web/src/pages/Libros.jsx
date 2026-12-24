import { useEffect, useState } from "react";
import { api, descargar } from "../api";
import { Campo, ErrorBanner } from "../components/Modal";
import { fmt, fmtFecha } from "../format";
import { useIsMobile } from "../useMediaQuery";

const iso = (d) => d.toLocaleDateString("en-CA");
function rangoDe(preset) {
  const hoy = new Date();
  const y = hoy.getFullYear(), m = hoy.getMonth();
  if (preset === "mes") return [iso(new Date(y, m, 1)), iso(hoy)];
  if (preset === "anterior") return [iso(new Date(y, m - 1, 1)), iso(new Date(y, m, 0))];
  if (preset === "hoy") return [iso(hoy), iso(hoy)];
  return null;
}
const PRESETS = [["hoy", "Hoy"], ["mes", "Este mes"], ["anterior", "Mes pasado"]];
const GRANDE = { fontFamily: "'Bricolage Grotesque', Figtree, sans-serif", fontSize: 24, fontWeight: 700 };
const hora = (ts) => new Date(ts).toLocaleTimeString("es-CO", { hour: "2-digit", minute: "2-digit" });

function Cifra({ etiqueta, valor, color, nota }) {
  return (
    <div className="card" style={{ padding: 16, display: "flex", flexDirection: "column", gap: 4 }}>
      <span className="muted" style={{ fontSize: 13, fontWeight: 600 }}>{etiqueta}</span>
      <span className="num" style={{ ...GRANDE, color }}>{valor}</span>
      {nota && <span className="muted" style={{ fontSize: 12 }}>{nota}</span>}
    </div>
  );
}

// Libro diario de ingresos y egresos: lo que de verdad entró y salió de caja.
export default function Libros() {
  const isMobile = useIsMobile();
  const [preset, setPreset] = useState("mes");
  const [rango, setRango] = useState(rangoDe("mes"));
  // La respuesta guarda el rango que pidió: al cambiarlo, la anterior deja de mostrarse.
  const [resultado, setResultado] = useState({ clave: null, libro: null, error: "" });
  const [tipo, setTipo] = useState("");
  const [errorExcel, setErrorExcel] = useState("");
  const [bajando, setBajando] = useState(false);
  const incompleto = !rango[0] || !rango[1];
  const clave = rango.join("|");
  const actual = resultado.clave === clave ? resultado : { libro: null, error: "" };
  const libro = actual.libro;
  const error = actual.error || errorExcel;

  useEffect(() => {
    if (incompleto) return undefined;
    let vigente = true;
    api.libroDiario(rango[0], rango[1])
      .then((r) => vigente && setResultado({ clave, libro: r, error: "" }))
      .catch((err) => vigente && setResultado({ clave, libro: null, error: err.message }));
    return () => { vigente = false; };
  }, [rango, incompleto, clave]);

  const elegir = (k) => { setPreset(k); setRango(rangoDe(k)); };
  const bajar = () => {
    setBajando(true);
    setErrorExcel("");
    descargar(`/libros/diario.xlsx?desde=${rango[0]}&hasta=${rango[1]}`, "Libro diario.xlsx")
      .catch((err) => setErrorExcel(err.message)).finally(() => setBajando(false));
  };
  const movimientos = (libro?.movimientos || []).filter((m) => !tipo || m.tipo === tipo);
  const t = libro?.totales;

  return (
    <>
      <header style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          <h1 style={{ fontSize: isMobile ? 26 : 30 }}>Libro diario</h1>
          {!isMobile && <div className="muted" style={{ fontSize: 14 }}>Ingresos y egresos de caja, día por día</div>}
        </div>
        <button type="button" className="btn btn-p" disabled={incompleto || bajando || !libro} onClick={bajar}>
          {bajando ? "Generando…" : "Descargar Excel"}
        </button>
      </header>
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "flex-end" }}>
        <div className="seg" role="tablist" aria-label="Periodo">
          {PRESETS.map(([k, n]) => (
            <button key={k} type="button" role="tab" aria-selected={preset === k} className={preset === k ? "on" : ""} onClick={() => elegir(k)}>{n}</button>
          ))}
        </div>
        <Campo etiqueta="Desde"><input className="inp" type="date" value={rango[0]} onChange={(e) => { setPreset(""); setRango([e.target.value, rango[1]]); }} /></Campo>
        <Campo etiqueta="Hasta"><input className="inp" type="date" value={rango[1]} onChange={(e) => { setPreset(""); setRango([rango[0], e.target.value]); }} /></Campo>
      </div>
      <ErrorBanner mensaje={error} />
      {incompleto && <div className="muted">Elige las dos fechas del rango.</div>}
      {!incompleto && !libro && !error && <div className="muted">Cargando…</div>}

      {libro && (
        <>
          <div style={{ display: "grid", gap: 12, gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))" }}>
            <Cifra etiqueta="Ingresos" valor={fmt(t.ingresos)} />
            <Cifra etiqueta="Egresos" valor={fmt(t.egresos)} />
            <Cifra etiqueta="Neto" valor={fmt(t.neto)} color={Number(t.neto) < 0 ? "var(--danger)" : undefined} />
            <Cifra etiqueta="Vendido a crédito" valor={fmt(t.vendido_a_credito)} nota="No entra a caja hasta que se abona" />
          </div>

          <section className="card" style={{ padding: 16, display: "flex", flexDirection: "column", gap: 8 }}>
            <h2 style={{ fontSize: 17 }}>Por tipo</h2>
            <div className="tabla">
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 14 }}>
                <thead><tr className="muted" style={{ textAlign: "left" }}><th>Tipo</th><th style={{ textAlign: "right" }}>Movimientos</th><th style={{ textAlign: "right" }}>Ingresos</th><th style={{ textAlign: "right" }}>Egresos</th></tr></thead>
                <tbody>
                  {libro.por_tipo.map((x) => (
                    <tr key={x.tipo} style={{ borderTop: "1px solid var(--border-2)" }}>
                      <td style={{ padding: "6px 0" }}>{x.tipo}</td>
                      <td className="num" style={{ textAlign: "right" }}>{x.cantidad}</td>
                      <td className="num" style={{ textAlign: "right" }}>{Number(x.ingresos) ? fmt(x.ingresos) : "—"}</td>
                      <td className="num" style={{ textAlign: "right" }}>{Number(x.egresos) ? fmt(x.egresos) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="card" style={{ padding: 16, display: "flex", flexDirection: "column", gap: 8 }}>
            <h2 style={{ fontSize: 17 }}>Por día</h2>
            {libro.por_dia.length === 0 && <span className="muted">Sin movimientos en el periodo.</span>}
            <div className="tabla">
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 14 }}>
                <thead><tr className="muted" style={{ textAlign: "left" }}><th>Día</th><th style={{ textAlign: "right" }}>Ingresos</th><th style={{ textAlign: "right" }}>Egresos</th><th style={{ textAlign: "right" }}>Neto</th></tr></thead>
                <tbody>
                  {libro.por_dia.map((d) => (
                    <tr key={d.dia} style={{ borderTop: "1px solid var(--border-2)" }}>
                      <td style={{ padding: "6px 0" }}>{fmtFecha(d.dia)}</td>
                      <td className="num" style={{ textAlign: "right" }}>{fmt(d.ingresos)}</td>
                      <td className="num" style={{ textAlign: "right" }}>{fmt(d.egresos)}</td>
                      <td className="num" style={{ textAlign: "right", fontWeight: 600, color: Number(d.neto) < 0 ? "var(--danger)" : undefined }}>{fmt(d.neto)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {libro.caja.movimientos.length > 0 && (
            <section className="card" style={{ padding: 16, display: "flex", flexDirection: "column", gap: 8 }}>
              <h2 style={{ fontSize: 17 }}>Ingresos y retiros de caja <span className="muted" style={{ fontSize: 13, fontWeight: 400 }}>· fuera del libro</span></h2>
              <span className="muted" style={{ fontSize: 13 }}>
                Plata que entró o salió de la caja sin ser venta ni gasto (el dueño saca plata, se mete para vueltos).
                Entró {fmt(libro.caja.entra)} · salió {fmt(libro.caja.sale)}.
              </span>
              <div className="tabla">
                <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
                  <tbody>
                    {libro.caja.movimientos.map((c, i) => (
                      <tr key={i} style={{ borderTop: "1px solid var(--border-2)" }}>
                        <td style={{ padding: "6px 8px 6px 0", whiteSpace: "nowrap" }}>{fmtFecha(c.fecha)} {hora(c.fecha)}</td>
                        <td style={{ paddingRight: 8 }}>{c.tipo}</td>
                        <td style={{ paddingRight: 8, whiteSpace: "nowrap" }}>{c.documento}</td>
                        <td style={{ paddingRight: 8, overflowWrap: "anywhere" }}>{c.detalle}</td>
                        <td className="num" style={{ textAlign: "right", whiteSpace: "nowrap" }}>{Number(c.entra) ? fmt(c.entra) : `− ${fmt(c.sale)}`}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          <section className="card" style={{ padding: 16, display: "flex", flexDirection: "column", gap: 8 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              <h2 style={{ fontSize: 17 }}>Movimientos <span className="muted" style={{ fontSize: 13, fontWeight: 400 }}>({movimientos.length})</span></h2>
              <select className="inp" aria-label="Filtrar por tipo" value={tipo} onChange={(e) => setTipo(e.target.value)} style={{ maxWidth: 240 }}>
                <option value="">Todos los tipos</option>
                {libro.por_tipo.map((x) => <option key={x.tipo} value={x.tipo}>{x.tipo}</option>)}
              </select>
            </div>
            <div className="tabla">
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
                <thead>
                  <tr className="muted" style={{ textAlign: "left" }}>
                    <th>Fecha</th><th>Tipo</th><th>Documento</th><th>Detalle</th><th>Método</th>
                    <th style={{ textAlign: "right" }}>Ingreso</th><th style={{ textAlign: "right" }}>Egreso</th>
                  </tr>
                </thead>
                <tbody>
                  {movimientos.map((m, i) => (
                    <tr key={i} style={{ borderTop: "1px solid var(--border-2)", verticalAlign: "top" }}>
                      <td style={{ padding: "6px 8px 6px 0", whiteSpace: "nowrap" }}>{fmtFecha(m.fecha)} {hora(m.fecha)}</td>
                      <td style={{ paddingRight: 8 }}>{m.tipo}</td>
                      <td style={{ paddingRight: 8, whiteSpace: "nowrap" }}>{m.documento}</td>
                      <td style={{ paddingRight: 8, overflowWrap: "anywhere" }}>{m.detalle}{m.categoria ? <span className="muted"> · {m.categoria}</span> : ""}</td>
                      <td style={{ paddingRight: 8 }}>{m.metodo || "—"}</td>
                      <td className="num" style={{ textAlign: "right", whiteSpace: "nowrap" }}>{Number(m.ingreso) ? fmt(m.ingreso) : ""}</td>
                      <td className="num" style={{ textAlign: "right", whiteSpace: "nowrap" }}>{Number(m.egreso) ? fmt(m.egreso) : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <span className="muted" style={{ fontSize: 12 }}>
              Base de caja: una venta fiada cuenta cuando se abona; un egreso anulado resta el día de la anulación;
              los cruces de cuentas aparecen como ingreso y egreso a la vez. No incluye traslados entre cajas, bases ni ingresos o retiros manuales de caja.
            </span>
          </section>
        </>
      )}
    </>
  );
}
