"""Room sensor states and recorder history, using the same source as HA charts."""
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from app.services.home_assistant_client import (
    HomeAssistantUnavailable, get_entity_history, get_entity_states,
    get_home_assistant_config,
)

METRICS = {
    "temperature_c": "temperature", "humidity_percent": "humidity",
    "battery_percent": "battery", "linkquality": "linkquality",
}
_states_cache = None
_states_lock = threading.Lock()


def sensor_states():
    global _states_cache
    config = get_home_assistant_config()
    key = (config["url"], config["token"])
    with _states_lock:
        if _states_cache and _states_cache[0] == key and time.monotonic() < _states_cache[1]:
            return _states_cache[2]
        states = get_entity_states()
        if not isinstance(states, list):
            raise HomeAssistantUnavailable("Home Assistant returned invalid sensor states.")
        _states_cache = (key, time.monotonic() + 20, states)
        return states


def normalise(value):
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def resolve_sensors(device_name, topic_name, states):
    """Exact names only: never silently substitute a different room's sensor."""
    try:
        configured = json.loads(os.getenv("HOME_ASSISTANT_ENVIRONMENT_ENTITIES", "") or "{}")
        overrides = configured.get(device_name, {})
        if not isinstance(overrides, dict):
            raise ValueError()
    except (ValueError, AttributeError):
        raise HomeAssistantUnavailable("HOME_ASSISTANT_ENVIRONMENT_ENTITIES must map rooms to metric/entity mappings.")
    by_id = {state.get("entity_id"): state for state in states}
    resolved = {}
    for metric, suffix in METRICS.items():
        explicit = overrides.get(suffix)
        if explicit:
            if explicit in by_id:
                resolved[metric] = by_id[explicit]
            continue
        expected = {normalise(f"{topic_name}_{suffix}"), normalise(f"{device_name}_{suffix}")}
        matches = [state for state in states
                   if str(state.get("entity_id", "")).startswith("sensor.")
                   and (normalise(state["entity_id"][7:]) in expected
                        or normalise((state.get("attributes") or {}).get("friendly_name", "")) in expected)]
        if len(matches) == 1:
            resolved[metric] = matches[0]
    if "temperature_c" not in resolved and "humidity_percent" not in resolved:
        raise HomeAssistantUnavailable(f"No Home Assistant temperature/humidity entities matched {device_name}. Set HOME_ASSISTANT_ENVIRONMENT_ENTITIES for renamed entities.")
    return resolved


def numeric_state(state, metric, attributes=None):
    try:
        value = float(state)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    unit = (attributes or {}).get("unit_of_measurement")
    if metric == "temperature_c":
        if unit == "°F":
            value = (value - 32) * 5 / 9
        elif unit == "K":
            value -= 273.15
    return value


def get_room_reading(device_name, topic_name, states):
    sensors = resolve_sensors(device_name, topic_name, states)
    primary = sensors.get("temperature_c") or sensors["humidity_percent"]
    stamp = primary.get("last_reported") or primary.get("last_updated") or primary.get("last_changed")
    return {
        "device_name": device_name, "topic": f"home_assistant/{topic_name}",
        "source": "home_assistant", "captured_at": stamp, "payload_at": stamp,
        "available": any(numeric_state(state.get("state"), metric) is not None
                         for metric, state in sensors.items()
                         if metric in ("temperature_c", "humidity_percent")),
        "temperature_c": None, "humidity_percent": None, "battery_percent": None,
        "linkquality": None, "co2_ppm": None, "voc_index": None, "air_quality": None,
        **{metric: numeric_state(state.get("state"), metric, state.get("attributes"))
           for metric, state in sensors.items()},
    }


def get_room_history(device_name, topic_name, hours):
    sensors = resolve_sensors(device_name, topic_name, sensor_states())
    metrics = {metric: state for metric, state in sensors.items()
               if metric in ("temperature_c", "humidity_percent")}
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    series = get_entity_history([state["entity_id"] for state in metrics.values()], start, end)
    if not isinstance(series, list):
        raise HomeAssistantUnavailable("Home Assistant returned invalid sensor history.")
    by_entity = {state["entity_id"]: (metric, state.get("attributes") or {})
                 for metric, state in metrics.items()}
    events = {}
    for history in series:
        if not history:
            continue
        descriptor = by_entity.get(history[0].get("entity_id"))
        if not descriptor:
            continue
        metric, attributes = descriptor
        for state in history:
            raw_stamp = state.get("last_updated") or state.get("last_changed")
            try:
                stamp = datetime.fromisoformat(raw_stamp.replace("Z", "+00:00"))
                if stamp.tzinfo is None or stamp > end:
                    continue
                # HA includes the state at the window boundary.
                stamp = max(start, stamp)
            except (TypeError, ValueError, AttributeError):
                continue
            events.setdefault(stamp, {})[metric] = numeric_state(state.get("state"), metric, attributes)
    current = {"temperature_c": None, "humidity_percent": None}
    readings = []
    for stamp, changes in sorted(events.items()):
        current.update(changes)
        readings.append({"device_name": device_name, "captured_at": stamp.isoformat(),
                         "payload_at": stamp.isoformat(), **current})
    return {"device_name": device_name, "hours": hours, "source": "home_assistant",
            "start_at": start.isoformat(), "end_at": end.isoformat(), "readings": readings}
