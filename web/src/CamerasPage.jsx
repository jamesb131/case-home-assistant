import { useEffect, useRef, useState } from "react";
import Hls from "hls.js";
import { API_BASE, API_TOKEN, apiFetch } from "./config";
import "./cameras.css";

function cameraUrl(path) {
  const base = new URL(API_BASE, window.location.origin);
  const resolved = new URL(path, base.origin);
  if (resolved.origin !== base.origin) throw new Error("Unexpected camera stream origin");
  if (API_TOKEN) resolved.searchParams.set("token", API_TOKEN);
  return resolved.toString();
}

function endpoint(key, suffix) {
  return `${API_BASE}/cameras/${encodeURIComponent(key)}/${suffix}`;
}

export default function CamerasPage({ cameras, error }) {
  const [expanded, setExpanded] = useState(null);
  return (
    <div>
      <section style={{ marginBottom: 18 }}>
        <h1 style={{ margin: 0, fontSize: 32 }}>Cameras</h1>
        <div className="muted" style={{ marginTop: 8 }}>Select a camera for a full-screen view</div>
      </section>
      {error && <div className="card" role="alert">{error}</div>}
      {!cameras.length && !error && <div className="card">No cameras configured.</div>}
      <div className="cameraGrid">
        {cameras.map((camera) => <CameraCard key={camera.key} camera={camera}
          expanded={expanded === camera.key} suspended={expanded !== null && expanded !== camera.key}
          onExpand={() => setExpanded(camera.key)} onClose={() => setExpanded(null)} />)}
      </div>
    </div>
  );
}

function CameraCard({ camera, expanded, suspended, onExpand, onClose }) {
  const [stream, setStream] = useState(null);
  const [fallback, setFallback] = useState(false);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [hidden, setHidden] = useState(document.hidden);
  const videoRef = useRef(null);
  const sectionRef = useRef(null);
  const expandRef = useRef(null);
  const closeRef = useRef(null);
  const inactive = suspended || hidden;

  useEffect(() => {
    const sync = () => setHidden(document.hidden);
    document.addEventListener("visibilitychange", sync);
    return () => document.removeEventListener("visibilitychange", sync);
  }, []);

  useEffect(() => {
    if (inactive) return;
    const controller = new AbortController();
    apiFetch(endpoint(camera.key, "stream"), { signal: controller.signal })
      .then((res) => { if (!res.ok) throw new Error("Live stream unavailable"); return res.json(); })
      .then((data) => { if (!controller.signal.aborted) { setStream(cameraUrl(data.url)); setFallback(false); setError(null); } })
      .catch(() => { if (!controller.signal.aborted) { setStream(null); setFallback(true); } });
    return () => controller.abort();
  }, [camera.key, inactive, attempt]);

  useEffect(() => {
    const video = videoRef.current;
    if (inactive || !stream || fallback || !video) return;
    let hls;
    let disposed = false;
    const play = () => video.play().catch(() => { if (!disposed) setError("Tap the camera play button to start video."); });
    const fail = () => { if (!disposed) { setFallback(true); setError(null); } };
    if (Hls.isSupported()) {
      hls = new Hls({ lowLatencyMode: true, liveSyncDurationCount: 2, liveMaxLatencyDurationCount: 4,
        maxLiveSyncPlaybackRate: 1.2, backBufferLength: 10, maxBufferLength: 8,
        xhrSetup: (xhr) => { if (API_TOKEN) xhr.setRequestHeader("Authorization", `Bearer ${API_TOKEN}`); },
      });
      hls.loadSource(stream);
      hls.attachMedia(video);
      hls.on(Hls.Events.MANIFEST_PARSED, play);
      hls.on(Hls.Events.ERROR, (_event, data) => { if (data.fatal) fail(); });
    } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
      video.src = stream;
      video.onerror = fail;
      play();
    } else fail();
    return () => {
      disposed = true;
      if (hls) hls.destroy();
      video.onerror = null;
      video.pause(); video.removeAttribute("src"); video.load();
    };
  }, [stream, fallback, inactive]);

  useEffect(() => {
    if (!expanded) return;
    const previous = document.activeElement;
    closeRef.current?.focus();
    const keydown = (event) => {
      if (event.key === "Escape") { event.preventDefault(); onClose(); }
      if (event.key === "Tab") {
        const buttons = [...sectionRef.current.querySelectorAll("button:not(:disabled)")];
        const first = buttons[0], last = buttons[buttons.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", keydown);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.removeEventListener("keydown", keydown); document.body.style.overflow = overflow; previous?.focus(); };
  }, [expanded, onClose]);

  return (
    <section ref={sectionRef} className={`card cameraCard${expanded ? " cameraExpanded" : ""}`}
      role={expanded ? "dialog" : undefined} aria-modal={expanded ? true : undefined} aria-label={camera.name}>
      <div className="cameraViewport">
        {inactive ? <span>Preview paused</span> : fallback
          ? <img src={cameraUrl(endpoint(camera.key, "mjpeg"))} alt={`${camera.name} live view`}
              onError={() => setError("Camera unavailable. Retry to reconnect.")} />
          : <video ref={videoRef} muted autoPlay playsInline />}
        {!expanded && <button ref={expandRef} className="cameraOpen" onClick={onExpand} aria-label={`Open ${camera.name} full screen`} />}
      </div>
      <div className="cameraToolbar">
        <div style={{ minWidth: 0 }}><h2 style={{ margin: 0, fontSize: 20 }}>{camera.name}</h2>
          <div className="tiny">{inactive ? "Preview paused" : fallback ? "MJPEG fallback · limited frame rate" : "Live video"}</div>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button className="button" onClick={() => { setStream(null); setFallback(false); setError(null); setAttempt((n) => n + 1); }}>Retry</button>
          {expanded ? <button ref={closeRef} className="button" onClick={onClose}>Close</button>
            : <button className="button" onClick={onExpand}>Full screen</button>}
        </div>
      </div>
      {error && <div className="cameraError" role="status">{error}{!fallback && <button className="button" onClick={() => videoRef.current?.play().then(() => setError(null)).catch(() => {})}>Play</button>}</div>}
    </section>
  );
}
