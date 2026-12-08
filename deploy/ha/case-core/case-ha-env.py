import json
import os
import shlex
from pathlib import Path


OPTIONS_PATH = Path("/data/options.json")

OPTION_ENV_MAP = {
    "postgres_host": "POSTGRES_HOST",
    "postgres_port": "POSTGRES_PORT",
    "postgres_user": "POSTGRES_USER",
    "postgres_password": "POSTGRES_PASSWORD",
    "postgres_db": "POSTGRES_DB",
    "google_calendar_id": "GOOGLE_CALENDAR_ID",
    "google_import_dir": "GOOGLE_IMPORT_DIR",
    "ollama_url": "OLLAMA_URL",
    "ollama_model": "OLLAMA_MODEL",
    "ollama_status_timeout": "OLLAMA_STATUS_TIMEOUT",
    "ollama_chat_timeout": "OLLAMA_CHAT_TIMEOUT",
    "case_cors_origins": "CASE_CORS_ORIGINS",
    "case_api_token": "CASE_API_TOKEN",
    "case_web_api_base_url": "CASE_WEB_API_BASE_URL",
    "case_web_api_token": "CASE_WEB_API_TOKEN",
    "log_interval": "LOG_INTERVAL",
    "weather_poll_interval": "WEATHER_POLL_INTERVAL",
    "calendar_poll_interval": "CALENDAR_POLL_INTERVAL",
    "bins_poll_interval": "BINS_POLL_INTERVAL",
    "status_poll_interval": "STATUS_POLL_INTERVAL",
    "retention_interval": "RETENTION_INTERVAL",
    "recurring_task_interval": "RECURRING_TASK_INTERVAL",
    "recurring_task_days_ahead": "RECURRING_TASK_DAYS_AHEAD",
    "energy_retention_days": "ENERGY_RETENTION_DAYS",
    "sigenergy_host": "SIGENERGY_HOST",
    "sigenergy_port": "SIGENERGY_PORT",
    "gaggimate_host": "GAGGIMATE_HOST",
    "gaggimate_ws_protocol": "GAGGIMATE_WS_PROTOCOL",
    "gaggimate_timeout": "GAGGIMATE_TIMEOUT",
    "gaggimate_poll_interval": "GAGGIMATE_POLL_INTERVAL",
    "home_assistant_url": "HOME_ASSISTANT_URL",
    "home_assistant_token": "HOME_ASSISTANT_TOKEN",
    "home_assistant_environment_entities": "HOME_ASSISTANT_ENVIRONMENT_ENTITIES",
    "case_camera_entities": "CASE_CAMERA_ENTITIES",
    "ev_power_entity_id": "EV_POWER_ENTITY_ID",
    "ev_total_consumption_entity_id": "EV_TOTAL_CONSUMPTION_ENTITY_ID",
    "ev_charging_threshold_kw": "EV_CHARGING_THRESHOLD_KW",
    "roborock_vacuum_entity_id": "ROBOROCK_VACUUM_ENTITY_ID",
    "roborock_battery_entity_id": "ROBOROCK_BATTERY_ENTITY_ID",
    "roborock_route_entities": "ROBOROCK_ROUTE_ENTITIES",
    "roborock_poll_interval": "ROBOROCK_POLL_INTERVAL",
    "airtouch_backend": "AIRTOUCH_BACKEND",
    "airtouch_host": "AIRTOUCH_HOST",
    "yardian_host": "YARDIAN_HOST",
    "yardian_token": "YARDIAN_TOKEN",
    "hot_water_smart_enabled": "HOT_WATER_SMART_ENABLED",
    "hot_water_shelly_host": "HOT_WATER_SHELLY_HOST",
    "hot_water_switch_id": "HOT_WATER_SWITCH_ID",
    "hot_water_heater_kw": "HOT_WATER_HEATER_KW",
    "airtouch_ac_entity_id": "AIRTOUCH_AC_ENTITY_ID",
    "airtouch_zone_entities": "AIRTOUCH_ZONE_ENTITIES",
    "news_feeds": "NEWS_FEEDS",
    "news_refresh_interval_seconds": "NEWS_REFRESH_INTERVAL_SECONDS",
    "zigbee_mqtt_server": "ZIGBEE_MQTT_SERVER",
    "zigbee_mqtt_username": "ZIGBEE_MQTT_USERNAME",
    "zigbee_mqtt_password": "ZIGBEE_MQTT_PASSWORD",
    "zigbee_mqtt_base_topic": "ZIGBEE_MQTT_BASE_TOPIC",
    "zigbee_mqtt_timeout": "ZIGBEE_MQTT_TIMEOUT",
    "zigbee_meter_devices": "ZIGBEE_METER_DEVICES",
    "zigbee_meter_poll_interval": "ZIGBEE_METER_POLL_INTERVAL",
    "zigbee_environment_devices": "ZIGBEE_ENVIRONMENT_DEVICES",
    "zigbee_environment_poll_interval": "ZIGBEE_ENVIRONMENT_POLL_INTERVAL",
    "school_calendar_feeds": "SCHOOL_CALENDAR_FEEDS",
    "school_calendar_refresh_interval_seconds": "SCHOOL_CALENDAR_REFRESH_INTERVAL_SECONDS",
    "school_calendar_primary_audience": "SCHOOL_CALENDAR_PRIMARY_AUDIENCE",
    "internet_monitor_url": "INTERNET_MONITOR_URL",
}


def load_options():
    if not OPTIONS_PATH.exists():
        return {}

    with OPTIONS_PATH.open() as handle:
        return json.load(handle)


def emit_export(name, value):
    print(f"export {name}={shlex.quote(str(value))}")


def main():
    options = load_options()

    for option_key, env_name in OPTION_ENV_MAP.items():
        value = options.get(option_key)
        if value is None:
            continue
        emit_export(env_name, value)

    emit_export("GOOGLE_DIR", os.getenv("GOOGLE_DIR", "/data/google"))


if __name__ == "__main__":
    main()
