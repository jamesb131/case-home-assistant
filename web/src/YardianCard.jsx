import { useEffect, useState } from "react";
import { API_BASE, apiFetch } from "./config";

export default function YardianCard() {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState(null);
  const [minutes, setMinutes] = useState(5);
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      try {
        const res = await apiFetch(`${API_BASE}/iot/yardian/status`, { signal: controller.signal });
        if (!res.ok) throw new Error("Reticulation status unavailable");
        const data = await res.json();
        if (!controller.signal.aborted) setStatus(data);
      } catch (err) { if (!controller.signal.aborted) setError(err.message); }
    };
    load();
    const timer = setInterval(load, 30000);
    return () => { controller.abort(); clearInterval(timer); };
  }, [revision]);
  async function command(action, zoneId) {
    setBusy(true); setError(null);
    try {
      const res = await apiFetch(`${API_BASE}/iot/yardian/command`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ command: action, zone_id: zoneId, duration_minutes: minutes }) });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Reticulation command failed");
      setRevision((value) => value + 1);
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  return (
    <section className="card" style={{ marginBottom: 18 }}>
      <div className="muted">Yardian Pro</div>
      <h2 style={{ margin: "6px 0 12px" }}>Reticulation</h2>
      <p className="muted">{status?.message || "Connecting…"}</p>
      {error && <p role="alert" style={{ color: "#b91c1c" }}>{error}</p>}
      {status?.available && <>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "center", marginBottom: 14 }}>
          <label>Water for <select value={minutes} onChange={(event) => setMinutes(Number(event.target.value))} disabled={busy}>
            {[1, 2, 5, 10, 15, 20, 30, 60].map((n) => <option key={n} value={n}>{n} min</option>)}
          </select></label>
          <button className="button" disabled={busy} onClick={() => command("stop")}>Stop watering</button>
        </div>
        {(status.standby || status.rain_delay || status.freeze_prevent) ? <p>Controller has watering paused.</p> : null}
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 180px), 1fr))", gap: 10 }}>
          {status.zones.map((zone) => <button key={zone.id} className="button"
            disabled={busy || !zone.enabled || status.standby || !!status.rain_delay || status.freeze_prevent || zone.watering}
            onClick={() => command("start", zone.id)} style={{ background: zone.watering ? "#dcfce7" : "#f1f5f9", color: "#14532d" }}>
            {zone.name} · {zone.watering ? "Watering" : zone.enabled ? "Start" : "Disabled"}
          </button>)}
        </div>
      </>}
    </section>
  );
}
