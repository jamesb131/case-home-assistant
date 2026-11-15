import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from app.case.handlers.household_handler import describe_bins, get_bin_schedule
from app.repositories.system_snapshots_repository import (
    record_heartbeat,
    upsert_snapshot,
)
from app.repositories.gaggimate_repository import insert_gaggimate_reading
from app.repositories.task_templates_repository import generate_recurring_tasks
from app.services.energy_repository import (
    insert_energy_reading,
    prune_energy_readings,
    refresh_energy_daily_rollups,
)
from app.services.gaggimate_client import (
    get_gaggimate_status,
    offline_status as offline_gaggimate_status,
)
from app.services.calendar_sync import sync_all_calendars
from app.services.news_client import refresh_news
from app.services.roborock_client import get_roborock_status
from app.services.sigenergy_client import get_energy_snapshot, read_sigenergy_registers
from app.services.sigenergy_repository import insert_raw_registers
from app.services.weather_client import get_weather_summary
from app.services.zigbee_environment_service import poll_zigbee_environment
from app.services.zigbee_meter_service import poll_zigbee_meters
from app.services.shelly_energy_client import ShellyEnergyUnavailable, read_shelly_em
from app.services.hot_water_service import poll_hot_water


LOG_INTERVAL_SECONDS = int(os.getenv("LOG_INTERVAL", "30"))
WEATHER_INTERVAL_SECONDS = int(os.getenv("WEATHER_POLL_INTERVAL", "900"))
CALENDAR_INTERVAL_SECONDS = int(os.getenv("CALENDAR_POLL_INTERVAL", "900"))
BINS_INTERVAL_SECONDS = int(os.getenv("BINS_POLL_INTERVAL", "3600"))
STATUS_INTERVAL_SECONDS = int(os.getenv("STATUS_POLL_INTERVAL", "60"))
RETENTION_INTERVAL_SECONDS = int(os.getenv("RETENTION_INTERVAL", "86400"))
RECURRING_TASK_INTERVAL_SECONDS = int(os.getenv("RECURRING_TASK_INTERVAL", "3600"))
RECURRING_TASK_DAYS_AHEAD = int(os.getenv("RECURRING_TASK_DAYS_AHEAD", "21"))
ENERGY_RETENTION_DAYS = int(os.getenv("ENERGY_RETENTION_DAYS", "0"))
GAGGIMATE_INTERVAL_SECONDS = int(os.getenv("GAGGIMATE_POLL_INTERVAL", "60"))
ROBOROCK_INTERVAL_SECONDS = int(os.getenv("ROBOROCK_POLL_INTERVAL", "60"))
NEWS_INTERVAL_SECONDS = int(os.getenv("NEWS_REFRESH_INTERVAL_SECONDS", "1800"))
ZIGBEE_METER_INTERVAL_SECONDS = int(os.getenv("ZIGBEE_METER_POLL_INTERVAL", "30"))
ZIGBEE_ENVIRONMENT_INTERVAL_SECONDS = int(os.getenv("ZIGBEE_ENVIRONMENT_POLL_INTERVAL", "60"))
HOT_WATER_INTERVAL_SECONDS = 30
PERTH_TZ = ZoneInfo("Australia/Perth")


def log_energy_snapshot():
    snapshot = get_energy_snapshot()
    try:
        shelly = read_shelly_em()
        snapshot.update({
            "hot_water_kw": shelly.get("hot_water_kw"),
            "oven_kw": shelly.get("oven_kw"),
        })
    except ShellyEnergyUnavailable as exc:
        print(f"Shelly energy reading skipped: {exc}")
        snapshot.update({"hot_water_kw": None, "oven_kw": None})
    result = insert_energy_reading(snapshot)

    raw_register_count = 0
    try:
        raw_registers = read_sigenergy_registers()
        insert_raw_registers(raw_registers)
        raw_register_count = len(raw_registers)
    except Exception as exc:
        print(f"sigenergy raw register log skipped: {exc}")

    upsert_snapshot(
        "energy.latest",
        {
            "snapshot": snapshot,
            "inserted": result,
            "raw_register_count": raw_register_count,
        },
        ttl_seconds=max(LOG_INTERVAL_SECONDS * 4, 120),
    )

    return {
        "result": result,
        "snapshot": snapshot,
        "raw_register_count": raw_register_count,
    }


def poll_weather_snapshot():
    summary = get_weather_summary()
    return upsert_snapshot(
        "weather.summary",
        summary,
        ttl_seconds=WEATHER_INTERVAL_SECONDS * 3,
    )


def poll_calendar_snapshot():
    result = sync_all_calendars(days=60, max_results=100)
    events = result["events"]

    if not result["calendar_available"]:
        return upsert_snapshot(
            "calendar.upcoming",
            {
                "events": events,
                "calendar_available": False,
                "local_store_available": True,
                "synced_count": result["synced_count"],
            },
            status="error",
            ttl_seconds=CALENDAR_INTERVAL_SECONDS,
            error=result["error"],
        )

    return upsert_snapshot(
        "calendar.upcoming",
        {
            "events": events,
            "calendar_available": True,
            "local_store_available": True,
            "synced_count": result["synced_count"],
        },
        ttl_seconds=CALENDAR_INTERVAL_SECONDS * 3,
    )


def poll_bins_snapshot():
    now = datetime.now(PERTH_TZ)
    schedule = get_bin_schedule(now)

    return upsert_snapshot(
        "household.bins",
        {
            "pickup_date": schedule["pickup_date"].isoformat(),
            "put_out_date": schedule["put_out_date"].isoformat(),
            "extra_bin": schedule["extra_bin"],
            "description": describe_bins(schedule),
        },
        ttl_seconds=BINS_INTERVAL_SECONDS * 3,
    )


def poll_worker_status():
    return record_heartbeat(
        "worker",
        details={
            "energy_interval_seconds": LOG_INTERVAL_SECONDS,
            "hot_water_interval_seconds": HOT_WATER_INTERVAL_SECONDS,
            "weather_interval_seconds": WEATHER_INTERVAL_SECONDS,
            "calendar_interval_seconds": CALENDAR_INTERVAL_SECONDS,
            "bins_interval_seconds": BINS_INTERVAL_SECONDS,
            "recurring_task_interval_seconds": RECURRING_TASK_INTERVAL_SECONDS,
            "recurring_task_days_ahead": RECURRING_TASK_DAYS_AHEAD,
            "gaggimate_interval_seconds": GAGGIMATE_INTERVAL_SECONDS,
            "roborock_interval_seconds": ROBOROCK_INTERVAL_SECONDS,
            "news_interval_seconds": NEWS_INTERVAL_SECONDS,
            "zigbee_meter_interval_seconds": ZIGBEE_METER_INTERVAL_SECONDS,
            "zigbee_environment_interval_seconds": ZIGBEE_ENVIRONMENT_INTERVAL_SECONDS,
        },
    )


def poll_recurring_tasks():
    result = generate_recurring_tasks(days_ahead=RECURRING_TASK_DAYS_AHEAD)

    return upsert_snapshot(
        "tasks.recurring",
        {
            "days_ahead": RECURRING_TASK_DAYS_AHEAD,
            "created_count": result["created_count"],
            "created_task_ids": [
                task["id"]
                for task in result["created"]
            ],
        },
        ttl_seconds=RECURRING_TASK_INTERVAL_SECONDS * 3,
    )


def poll_gaggimate_snapshot():
    status = "ok"

    try:
        snapshot = get_gaggimate_status()
    except Exception as exc:
        status = "error"
        snapshot = offline_gaggimate_status(exc)

    result = insert_gaggimate_reading(snapshot)

    return upsert_snapshot(
        "iot.gaggimate",
        {
            "snapshot": snapshot,
            "inserted": result,
        },
        status=status,
        ttl_seconds=GAGGIMATE_INTERVAL_SECONDS * 3,
        error=snapshot.get("error"),
    )


def poll_roborock_snapshot():
    snapshot = get_roborock_status()
    status = "ok" if snapshot.get("available") else "error"

    return upsert_snapshot(
        "iot.roborock",
        {"snapshot": snapshot},
        status=status,
        ttl_seconds=ROBOROCK_INTERVAL_SECONDS * 3,
        error=None if snapshot.get("available") else snapshot.get("message"),
    )


def poll_news_snapshot():
    result = refresh_news()
    status = "ok" if result.get("ok") else "error"

    return upsert_snapshot(
        "news.latest",
        result,
        status=status,
        ttl_seconds=NEWS_INTERVAL_SECONDS * 3,
        error="; ".join(result.get("errors") or []) or None,
    )


def poll_zigbee_meter_snapshot():
    result = poll_zigbee_meters()
    status = "ok" if result.get("ok") else "error"

    return upsert_snapshot(
        "iot.zigbee_meters",
        result,
        status=status,
        ttl_seconds=ZIGBEE_METER_INTERVAL_SECONDS * 3,
        error="; ".join(error["error"] for error in result.get("errors") or []) or None,
    )


def poll_zigbee_environment_snapshot():
    result = poll_zigbee_environment()
    status = "ok" if result.get("ok") else "error"

    return upsert_snapshot(
        "iot.zigbee_environment",
        result,
        status=status,
        ttl_seconds=ZIGBEE_ENVIRONMENT_INTERVAL_SECONDS * 3,
        error="; ".join(error["error"] for error in result.get("errors") or []) or None,
    )


def run_retention_jobs():
    rollup_days_back = (
        max(14, ENERGY_RETENTION_DAYS + 7)
        if ENERGY_RETENTION_DAYS > 0
        else 14
    )
    rolled_up_days = refresh_energy_daily_rollups(days_back=rollup_days_back)
    deleted_readings = (
        prune_energy_readings(ENERGY_RETENTION_DAYS)
        if ENERGY_RETENTION_DAYS > 0
        else 0
    )

    return upsert_snapshot(
        "retention.energy",
        {
            "rolled_up_days": rolled_up_days,
            "deleted_readings": deleted_readings,
            "energy_retention_days": ENERGY_RETENTION_DAYS,
            "pruning_enabled": ENERGY_RETENTION_DAYS > 0,
            "rollup_days_back": rollup_days_back,
        },
        ttl_seconds=RETENTION_INTERVAL_SECONDS * 2,
    )


def run_job(name, job):
    try:
        result = job()
        print(f"{name} ok")
        return result
    except Exception as exc:
        print(f"{name} error: {exc}")
        upsert_snapshot(
            f"job.{name}",
            {},
            status="error",
            ttl_seconds=300,
            error=str(exc),
        )
        return None


def worker_loop():
    print("CASE worker started")

    jobs = [
        {
            "name": "energy",
            "interval": LOG_INTERVAL_SECONDS,
            "job": log_energy_snapshot,
            "next_run": 0,
        },
        {
            "name": "hot_water",
            "interval": HOT_WATER_INTERVAL_SECONDS,
            "job": poll_hot_water,
            "next_run": 0,
        },
        {
            "name": "weather",
            "interval": WEATHER_INTERVAL_SECONDS,
            "job": poll_weather_snapshot,
            "next_run": 0,
        },
        {
            "name": "calendar",
            "interval": CALENDAR_INTERVAL_SECONDS,
            "job": poll_calendar_snapshot,
            "next_run": 0,
        },
        {
            "name": "bins",
            "interval": BINS_INTERVAL_SECONDS,
            "job": poll_bins_snapshot,
            "next_run": 0,
        },
        {
            "name": "status",
            "interval": STATUS_INTERVAL_SECONDS,
            "job": poll_worker_status,
            "next_run": 0,
        },
        {
            "name": "recurring_tasks",
            "interval": RECURRING_TASK_INTERVAL_SECONDS,
            "job": poll_recurring_tasks,
            "next_run": 0,
        },
        {
            "name": "gaggimate",
            "interval": GAGGIMATE_INTERVAL_SECONDS,
            "job": poll_gaggimate_snapshot,
            "next_run": 0,
        },
        {
            "name": "roborock",
            "interval": ROBOROCK_INTERVAL_SECONDS,
            "job": poll_roborock_snapshot,
            "next_run": 0,
        },
        {
            "name": "news",
            "interval": NEWS_INTERVAL_SECONDS,
            "job": poll_news_snapshot,
            "next_run": 0,
        },
        {
            "name": "zigbee_meters",
            "interval": ZIGBEE_METER_INTERVAL_SECONDS,
            "job": poll_zigbee_meter_snapshot,
            "next_run": 0,
        },
        {
            "name": "zigbee_environment",
            "interval": ZIGBEE_ENVIRONMENT_INTERVAL_SECONDS,
            "job": poll_zigbee_environment_snapshot,
            "next_run": 0,
        },
        {
            "name": "retention",
            "interval": RETENTION_INTERVAL_SECONDS,
            "job": run_retention_jobs,
            "next_run": 0,
        },
    ]

    while True:
        now = time.monotonic()

        for job in jobs:
            if now < job["next_run"]:
                continue

            run_job(job["name"], job["job"])
            job["next_run"] = now + job["interval"]

        time.sleep(1)


def main():
    worker_loop()


if __name__ == "__main__":
    main()
