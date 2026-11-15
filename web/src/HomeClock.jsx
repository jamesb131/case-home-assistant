import { useEffect, useState } from "react";

export default function HomeClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const update = () => setNow(new Date());
    const timer = setInterval(update, 1000);
    window.addEventListener("focus", update);
    return () => { clearInterval(timer); window.removeEventListener("focus", update); };
  }, []);
  return (
    <div className="homeClock" style={{ marginTop: 8, display: "flex", flexWrap: "wrap", gap: "6px 14px", alignItems: "baseline" }}>
      <time dateTime={now.toISOString()} style={{ fontSize: 24, fontWeight: 800, fontVariantNumeric: "tabular-nums", color: "inherit" }}>
        {now.toLocaleTimeString("en-AU", { timeZone: "Australia/Perth", hour: "numeric", minute: "2-digit", hour12: true }).toUpperCase()}
      </time>
      <span style={{ fontSize: 15 }}>
        {now.toLocaleDateString("en-AU", { timeZone: "Australia/Perth", weekday: "long", day: "numeric", month: "long" })}
      </span>
    </div>
  );
}
