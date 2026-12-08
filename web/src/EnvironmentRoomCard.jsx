import { useCallback, useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { prepareEnvironmentReadings } from "./environmentChart";
import "./environmentRoomCard.css";

const DAY = 24 * 60 * 60 * 1000;
const temperature = (value) => value === null || value === undefined || !Number.isFinite(Number(value))
  ? "--" : `${Number(value).toFixed(1)}°C`;
const timeLabel = (value) => new Date(value).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

function SensorGraph({ points, start, end, humidity = false, expanded = false }) {
  const key = humidity ? "humidity_percent" : "temperature_c";
  const unit = humidity ? "%" : "°C";
  const hasValues = points.some((point) => point[key] !== null && point[key] !== undefined);
  if (!hasValues) return <div className="roomGraphEmpty" style={{ height: expanded ? 240 : 180 }}>No {humidity ? "humidity" : "temperature"} history available</div>;

  return (
    <div className="roomSensorGraph" style={{ height: expanded ? 260 : 180 }}>
      <ResponsiveContainer width="100%" height="100%" minWidth={0}>
        <LineChart data={points} margin={{ top: 12, right: 12, bottom: 4, left: 0 }} accessibilityLayer={expanded}>
          <CartesianGrid stroke="#e2e8f0" vertical={false} />
          <XAxis dataKey="time" type="number" scale="time" domain={[start, end]}
            ticks={[start, start + DAY / 2, end]} tickFormatter={timeLabel}
            tick={{ fill: "#64748b", fontSize: 11 }} tickLine={false} axisLine={{ stroke: "#cbd5e1" }} minTickGap={8} />
          <YAxis width={48} tickCount={4} tick={{ fill: "#64748b", fontSize: 11 }} tickLine={false} axisLine={false}
            domain={([min, max]) => [Math.floor((min - 0.3) * 10) / 10, Math.ceil((Math.max(max, min + 0.4) + 0.3) * 10) / 10]}
            tickFormatter={(value) => humidity ? `${Math.round(value)}%` : `${Number(value).toFixed(1)}°`} />
          {expanded && <Tooltip labelFormatter={(value) => new Date(value).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
            formatter={(value) => [`${Number(value).toFixed(1)}${unit}`, humidity ? "Humidity" : "Temperature"]}
            contentStyle={{ borderRadius: 12, border: "1px solid #e2e8f0", fontSize: 13 }} />}
          <Line dataKey={key} name={humidity ? "Humidity" : "Temperature"} type="linear"
            stroke={humidity ? "#a78bfa" : "#38bdf8"} strokeWidth={1.5}
            dot={false} activeDot={expanded ? { r: 4 } : false} connectNulls={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

function RoomHistoryDialog({ reading, points, start, end, onClose }) {
  const dialog = useRef(null);
  const titleId = useId();
  useEffect(() => {
    const previousFocus = document.activeElement;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const closeButton = dialog.current.querySelector("button");
    closeButton.focus();
    function handleKey(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
      // The close button is the only control; keep chart keyboard navigation inside the dialog.
      if (event.key === "Tab") {
        const controls = [...dialog.current.querySelectorAll('button, [tabindex="0"]')];
        const first = controls[0];
        const last = controls[controls.length - 1];
        if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog.current)) {
          event.preventDefault(); last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault(); first.focus();
        }
      }
    }
    document.addEventListener("keydown", handleKey);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", handleKey);
      previousFocus?.focus();
    };
  }, [onClose]);

  return createPortal(
    <div className="roomHistoryBackdrop" onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <section ref={dialog} className="roomHistoryDialog" role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}>
        <header className="roomHistoryHeader">
          <div>
            <h2 id={titleId}>{reading.device_name}</h2>
            <div className="muted">Last 24 hours · {temperature(reading.temperature_c)}</div>
          </div>
          <button className="button secondary" onClick={onClose} aria-label="Close room history">Close</button>
        </header>
        <h3 className="roomHistoryMetric temperature">Temperature · °C</h3>
        <SensorGraph points={points} start={start} end={end} expanded />
        <h3 className="roomHistoryMetric humidity">Humidity · %</h3>
        <SensorGraph points={points} start={start} end={end} humidity expanded />
        <div className="tiny">Touch or hover over either graph to inspect a reading.</div>
      </section>
    </div>, document.body,
  );
}

export default function EnvironmentRoomCard({ reading, history, historyEnd = 0 }) {
  const [expanded, setExpanded] = useState(false);
  const start = historyEnd - DAY;
  const points = prepareEnvironmentReadings(history, start, historyEnd);
  // Stable handler keeps focus and scroll state intact when readings refresh.
  const close = useCallback(() => setExpanded(false), []);
  return (
    <section className="card roomTemperatureCard">
      <div className="roomTemperatureHeading">
        <div>
          <div className="muted">{reading.device_name}</div>
          <div className="roomTemperatureValue">{temperature(reading.temperature_c)}</div>
        </div>
        <span className="tiny">24 hours</span>
      </div>
      <button className="roomGraphButton" onClick={() => setExpanded(true)} aria-label={`Expand ${reading.device_name} temperature and humidity history`}>
        <SensorGraph points={points} start={start} end={historyEnd} />
        <span className="roomGraphExpand">Expand graph ↗</span>
      </button>
      {expanded && <RoomHistoryDialog reading={reading} points={points} start={start} end={historyEnd} onClose={close} />}
    </section>
  );
}
