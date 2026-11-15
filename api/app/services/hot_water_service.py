"""Optional solar extensions around the Shelly's existing 08:00–17:10 schedule."""
import math
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from app.repositories.system_snapshots_repository import get_snapshot, upsert_snapshot

PERTH = ZoneInfo("Australia/Perth")


def hot_water_decision(now, energy, sunny, already_on=False, heater_kw=3.6):
    """Pure policy: never replace the ordinary daytime schedule."""
    minute = now.astimezone(PERTH).hour * 60 + now.astimezone(PERTH).minute
    if 480 <= minute < 1030:
        return None, "Shelly daytime schedule (8 am–5:10 pm)"
    if not (420 <= minute < 480 or 1030 <= minute < 1080):
        return False, "Outside solar extension hours; 6 pm cutoff"
    required = [energy.get(key) for key in ("battery_soc", "solar_kw", "grid_kw", "hot_water_kw")]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in required):
        return False, "Waiting for valid energy readings"
    soc, solar, grid, hot_water = required
    # Add the current heater draw back to export to estimate solar headroom.
    # This avoids switching off just because turning on consumed the surplus.
    headroom = max(0, hot_water) - grid
    sufficient = solar >= heater_kw and headroom >= heater_kw - (0.3 if already_on else 0)
    if minute < 480:
        allowed = soc >= (58 if already_on else 60) and sunny and sufficient
        return allowed, "Early start: 60% battery, strong solar forecast and surplus power" if allowed else "Waiting for 60% battery, a sunny forecast and enough surplus"
    allowed = soc >= (96 if already_on else 98) and sufficient
    return allowed, "Evening extension: full battery and surplus solar" if allowed else "Evening extension paused: battery or surplus too low"


def shelly_rpc(method, params=None):
    host = os.getenv("HOT_WATER_SHELLY_HOST", "192.168.0.4").strip()
    response = requests.post(f"http://{host}/rpc", json={"id": 1, "method": method, "params": params or {}}, timeout=5)
    response.raise_for_status()
    data = response.json()
    if "error" in data:
        raise RuntimeError("Shelly rejected the hot-water request")
    return data.get("result", data)


def has_daily_cutoff(jobs, switch_id):
    for job in jobs:
        fields = str(job.get("timespec", "")).upper().split()
        if not job.get("enable") or len(fields) != 6 or fields[:5] != ["0", "0", "18", "*", "*"]:
            continue
        days = fields[5]
        if days != "*" and set(days.split(",")) != {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"}:
            continue
        for call in job.get("calls", []):
            if call.get("method", "").lower() == "switch.set" and call.get("params", {}).get("id") == switch_id and call["params"].get("on") is False:
                return True
    return False


def fresh(snapshot, now, max_age):
    if not snapshot or snapshot.get("status") != "ok":
        return False
    try:
        captured = datetime.fromisoformat(str(snapshot["captured_at"]))
        return 0 <= (now - captured).total_seconds() <= max_age
    except (ValueError, TypeError, KeyError):
        return False


def poll_hot_water():
    now = datetime.now(PERTH)
    enabled = os.getenv("HOT_WATER_SMART_ENABLED", "false").lower() == "true"
    previous = (get_snapshot("iot.hot_water") or {}).get("payload") or {}
    state = {"enabled": enabled, "managed": previous.get("managed", False),
             "last_change": previous.get("last_change"), "candidate_since": previous.get("candidate_since"),
             "candidate": previous.get("candidate"), "reason": "Smart extensions disabled"}
    if not enabled:
        return upsert_snapshot("iot.hot_water", {**state, "managed": False}, ttl_seconds=120)
    switch_id = int(os.getenv("HOT_WATER_SWITCH_ID", "0"))
    try:
        relay = shelly_rpc("Switch.GetStatus", {"id": switch_id})
        state["on"] = relay["output"]
        cutoff = has_daily_cutoff(shelly_rpc("Schedule.List").get("jobs", []), switch_id)
        state["cutoff_ready"] = cutoff
        energy_snapshot = get_snapshot("energy.latest")
        weather_snapshot = get_snapshot("weather.summary")
        energy = (energy_snapshot or {}).get("payload", {}).get("snapshot", {})
        weather = (weather_snapshot or {}).get("payload", {})
        outlook = next((day for day in weather.get("daily_solar_outlook", []) if day.get("date") == now.date().isoformat()), {})
        sunny = fresh(weather_snapshot, now, 3600) and outlook.get("quality") in ("strong", "excellent")
        energy_fresh = fresh(energy_snapshot, now, 120)
        desired, reason = hot_water_decision(now, energy if energy_fresh else {}, sunny,
            already_on=bool(state["on"] and state["managed"]),
            heater_kw=float(os.getenv("HOT_WATER_HEATER_KW", "3.6")))
        state["reason"] = reason
        if desired is None:
            state.update(managed=False, candidate=None, candidate_since=None)
        else:
            urgent_off = not cutoff or not energy_fresh or now.hour >= 18 or now.hour < 7
            if not cutoff:
                desired = False
                state["reason"] = "Add an enabled daily 6 pm OFF schedule to the Shelly before smart extensions can run"
            if desired != state["candidate"]:
                state.update(candidate=desired, candidate_since=now.isoformat())
            stable_for = (now - datetime.fromisoformat(state["candidate_since"] or now.isoformat())).total_seconds()
            since_change = (now - datetime.fromisoformat(state["last_change"])).total_seconds() if state["last_change"] else 99999
            ready = urgent_off or (stable_for >= 120 and since_change >= 300)
            # Only switch off an extension CASE started; keep ordinary manual use intact.
            if ready and desired != state["on"] and (desired or state["managed"]):
                shelly_rpc("Switch.Set", {"id": switch_id, "on": desired})
                state.update(on=desired, managed=desired, last_change=now.isoformat())
            elif desired is False and state["on"] is False:
                state["managed"] = False
    except Exception as exc:
        state["reason"] = "Hot-water controller unavailable; check the Shelly connection"
        # If we own an extension, make a best-effort stop on lost telemetry.
        if state["managed"]:
            try:
                shelly_rpc("Switch.Set", {"id": switch_id, "on": False})
                state.update(on=False, managed=False, last_change=now.isoformat())
            except Exception:
                pass  # The independent device-local 18:00 cutoff remains in place.
        return upsert_snapshot("iot.hot_water", state, status="error", error=type(exc).__name__, ttl_seconds=120)
    return upsert_snapshot("iot.hot_water", state, ttl_seconds=120)
