from app.repositories.zigbee_environment_repository import (
    get_latest_zigbee_environment_readings,
    get_recent_zigbee_environment_readings,
    insert_zigbee_environment_reading,
)
from app.services.zigbee_mqtt_client import (
    ZigbeeMqttUnavailable,
    get_zigbee_mqtt_config,
    read_zigbee_environment,
)
from app.services.home_assistant_client import HomeAssistantUnavailable, get_home_assistant_config
from app.services.home_assistant_environment import get_room_history, get_room_reading, sensor_states


def poll_zigbee_environment():
    if get_home_assistant_config()["configured"]:
        status = get_zigbee_environment_status()
        return {**status, "ok": not status["snapshot_errors"], "errors": status["snapshot_errors"]}
    config = get_zigbee_mqtt_config()
    readings = []
    errors = []

    for device_name, topic_name in config["environment_devices"].items():
        try:
            snapshot = read_zigbee_environment(device_name, topic_name)
            insert_result = insert_zigbee_environment_reading(snapshot)
            readings.append(
                {
                    **snapshot,
                    "inserted": insert_result,
                }
            )
        except ZigbeeMqttUnavailable as exc:
            errors.append(
                {
                    "device_name": device_name,
                    "topic_name": topic_name,
                    "error": str(exc),
                }
            )

    return {
        "ok": not errors,
        "configured": config["environment_configured"],
        "devices": list(config["environment_devices"].keys()),
        "readings": readings,
        "errors": errors,
    }


def get_zigbee_environment_status():
    config = get_zigbee_mqtt_config()
    if get_home_assistant_config()["configured"]:
        readings, errors = [], []
        try:
            states = sensor_states()
            for name, topic in config["environment_devices"].items():
                try:
                    readings.append(get_room_reading(name, topic, states))
                except HomeAssistantUnavailable as exc:
                    errors.append({"device_name": name, "error": str(exc)})
        except HomeAssistantUnavailable as exc:
            errors = [{"device_name": name, "error": str(exc)}
                      for name in config["environment_devices"]]
        if errors:
            failed = {error["device_name"] for error in errors}
            readings.extend({**row, "source": "case_database"}
                            for row in get_latest_zigbee_environment_readings()
                            if row["device_name"] in failed)
        return {
            "configured": config["environment_configured"], "source": "home_assistant",
            "devices": list(config["environment_devices"]), "readings": readings,
            "snapshot_errors": errors, "snapshot_status": "error" if errors else "ok",
        }
    readings = get_latest_zigbee_environment_readings()

    return {
        "configured": config["environment_configured"],
        "devices": list(config["environment_devices"].keys()),
        "readings": readings,
    }


def get_zigbee_environment_history(device_name, hours=24, limit=20000):
    error = None
    if get_home_assistant_config()["configured"]:
        topic = get_zigbee_mqtt_config()["environment_devices"].get(device_name)
        if topic:
            try:
                return get_room_history(device_name, topic, hours)
            except HomeAssistantUnavailable as exc:
                error = str(exc)
    return {
        "device_name": device_name,
        "hours": hours,
        "source": "case_database",
        "history_error": error,
        "readings": get_recent_zigbee_environment_readings(
            device_name,
            hours=hours,
            limit=limit,
        ),
    }
