import { useEffect, useRef, useState } from "react";

// Animate the displayed record together so flow geometry and labels stay in sync.
export default function useAnimatedValues(target, resetKey, duration = 850) {
  const [display, setDisplay] = useState({ key: resetKey, values: target });
  const current = useRef(target);
  const previousKey = useRef(resetKey);
  const signature = JSON.stringify(target);
  useEffect(() => {
    const next = JSON.parse(signature);
    const from = current.current;
    const skip = previousKey.current !== resetKey || document.hidden
      || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    previousKey.current = resetKey;
    let frame;
    const start = performance.now();
    const tick = (time) => {
      const progress = skip ? 1 : Math.min(1, (time - start) / duration);
      const ease = 1 - (1 - progress) ** 3;
      const value = Object.fromEntries(Object.entries(next).map(([key, end]) => {
        const begin = from[key];
        return [key, typeof end === "number" && Number.isFinite(end) && typeof begin === "number" && Number.isFinite(begin)
          ? begin + (end - begin) * ease : end];
      }));
      current.current = value;
      setDisplay({ key: resetKey, values: value });
      if (progress < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [signature, resetKey, duration]);
  // Never present the previous period's units/values while the first frame is pending.
  return display.key === resetKey ? display.values : target;
}
