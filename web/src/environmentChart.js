// Keep every recorded change, including small peaks hidden by bucket averages.
export function prepareEnvironmentReadings(readings, start = -Infinity, end = Infinity) {
  const byTime = new Map();
  for (const reading of readings || []) {
    const time = new Date(reading.payload_at || reading.captured_at).getTime();
    if (Number.isFinite(time)) byTime.set(time, { ...byTime.get(time), ...reading, time });
  }
  const ordered = [...byTime.values()].sort((a, b) => a.time - b.time);
  let previous;
  for (const point of ordered) {
    if (point.time >= start) break;
    previous = point;
  }
  const visible = ordered.filter((point) => point.time >= start && point.time <= end);
  if (previous) visible.unshift({ ...previous, time: start });
  return visible;
}

export function metricScale(points, key) {
  const values = points.map((point) => point[key])
    .filter((value) => value !== null && value !== undefined && Number.isFinite(Number(value)))
    .map(Number);
  if (!values.length) return { min: 0, range: 1 };
  const min = Math.min(...values);
  return { min, range: Math.max(1, Math.max(...values) - min) };
}

export function environmentPath(points, key, width, height, padding, scale, start, end) {
  let connected = false;
  const commands = [];
  for (const point of points) {
    if (point.time < start || point.time > end) continue;
    const value = point[key];
    if (value === null || value === undefined || !Number.isFinite(Number(value))) {
      connected = false;
      continue;
    }
    const x = padding + ((point.time - start) / Math.max(1, end - start)) * (width - 2 * padding);
    const y = height - padding - ((Number(value) - scale.min) / scale.range) * (height - 2 * padding);
    commands.push(`${connected ? "L" : "M"} ${x.toFixed(2)} ${y.toFixed(2)}`);
    connected = true;
  }
  return commands.join(" ");
}
