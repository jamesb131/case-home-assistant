import test from 'node:test';
import assert from 'node:assert/strict';
import { prepareEnvironmentReadings, metricScale, environmentPath } from './environmentChart.js';

test('keeps dense history, sorts and merges duplicate timestamps', () => {
  const readings = Array.from({ length: 1000 }, (_, i) => ({ captured_at: new Date(i * 1000).toISOString(), temperature_c: i === 500 ? 40 : 22 }));
  const points = prepareEnvironmentReadings([...readings].reverse().concat(readings[0]));
  assert.equal(points.length, 1000);
  assert.equal(points[500].temperature_c, 40);
  assert.equal(points[0].time, 0);
});

test('uses sensor report time and retains the window boundary state', () => {
  const points = prepareEnvironmentReadings([
    { payload_at: new Date(10).toISOString(), captured_at: new Date(100).toISOString(), temperature_c: 22 },
    { captured_at: new Date(40).toISOString(), temperature_c: 23 },
  ], 20, 50);
  assert.deepEqual(points.map((p) => p.time), [20, 40]);
});

test('time spacing preserves short and long intervals; unknown states break lines', () => {
  const points = [
    { time: 0, temperature_c: 20 }, { time: 10, temperature_c: 21 },
    { time: 50, temperature_c: null }, { time: 100, temperature_c: 22 },
  ];
  const scale = metricScale(points, 'temperature_c');
  assert.deepEqual(scale, { min: 20, range: 2 });
  assert.equal(environmentPath(points, 'temperature_c', 100, 100, 0, scale, 0, 100), 'M 0.00 100.00 L 10.00 50.00 M 100.00 0.00');
});
