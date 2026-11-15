import { useEffect, useState } from "react";
import { API_BASE, apiFetch } from "./config";

export default function HotWaterCard() {
  const [status, setStatus] = useState(null);
  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      try {
        const response = await apiFetch(`${API_BASE}/iot/hot-water/status`, { signal: controller.signal });
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!controller.signal.aborted) setStatus(data);
      } catch { if (!controller.signal.aborted) setStatus({ reason: "Hot-water status unavailable" }); }
    };
    load();
    const timer = setInterval(load, 30000);
    return () => { controller.abort(); clearInterval(timer); };
  }, []);
  return <section className="card" style={{ marginBottom: 18 }}>
    <div className="muted">Solar-aware extensions</div>
    <h2 style={{ margin: "6px 0 12px" }}>Hot water</h2>
    <p style={{ marginBottom: 8 }}>{status?.reason || "Loading…"}</p>
    <div className="tiny">Early start from 7 am · Evening extension until 6 pm · Normal Shelly schedule stays in place</div>
    {status?.on !== undefined && <p style={{ marginBottom: 0, fontWeight: 700 }}>{status.on ? "Switch on" : "Switch off"}{status.managed ? " · CASE extension" : ""}</p>}
  </section>;
}
