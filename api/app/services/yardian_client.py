"""Yardian Pro local protocol, as used by Aeon Matrix's pyyardian client."""
import json
import os

import requests


class YardianUnavailable(RuntimeError):
    pass


def request_yardian(path, payload=None):
    host = os.getenv("YARDIAN_HOST", "192.168.0.159").strip()
    token = os.getenv("YARDIAN_TOKEN", "").strip()
    if not host or not token:
        raise YardianUnavailable("Add the Yardian access token in CASE settings to connect reticulation.")
    try:
        response = requests.request("GET" if payload is None else "POST",
            f"http://{host}:880/{path}", headers={"Yardian-Token": token}, json=payload, timeout=5)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise YardianUnavailable("Yardian did not respond. Check its local connection and token.") from exc
    if isinstance(data, dict) and data.get("iCode", 0) != 0:
        raise YardianUnavailable("Yardian rejected the request. Check its access token and device state.")
    return data.get("result", data) if isinstance(data, dict) else data


def get_yardian_status():
    configured = bool(os.getenv("YARDIAN_TOKEN", "").strip())
    try:
        info = request_yardian("API_GET_DEVICEINFO")
        if str(info.get("model", "")).upper().endswith(("C8", "C12")):
            raise YardianUnavailable("This firmware needs the newer Yardian controller API.")
        operation = request_yardian("API_MGR_GET_OPERINFO")
        active = request_yardian("API_ZONE_GET_OPENINGZONE")
        zones = [{"id": index, "name": zone[0], "enabled": zone[1] == 1, "watering": index in active}
                 for index, zone in enumerate(operation.get("zones", [])) if len(zone) >= 2]
        return {"configured": True, "available": True, "zones": zones,
                "standby": bool(operation.get("iStandby")), "rain_delay": operation.get("iRainDelay", 0),
                "freeze_prevent": bool(operation.get("fFreezePrevent")), "message": "Connected locally"}
    except YardianUnavailable as exc:
        return {"configured": configured, "available": False, "zones": [], "message": str(exc)}


def run_yardian_command(command, zone_id=None, duration_minutes=5):
    if command == "stop":
        result = request_yardian("", {"sEvent": "AE_IRR_STOP_INST_TASK"})
    elif command == "start":
        if not isinstance(duration_minutes, int) or not 1 <= duration_minutes <= 60:
            raise YardianUnavailable("Choose a watering duration between 1 and 60 minutes.")
        status = get_yardian_status()
        zone = next((z for z in status["zones"] if z["id"] == zone_id and z["enabled"]), None)
        if not status["available"] or not zone:
            raise YardianUnavailable("This zone is unavailable or disabled.")
        if status["standby"] or status["rain_delay"] or status["freeze_prevent"]:
            raise YardianUnavailable("Watering is paused by the controller. Check its standby, rain or freeze settings.")
        result = request_yardian("", {"sEvent": "AE_IRR_START_INST",
            "sPayload": json.dumps([[-1, 0, 0, zone_id, duration_minutes * 60]])})
    else:
        raise YardianUnavailable("Unsupported reticulation command.")
    return {"ok": True, "command": command, "result": result}
