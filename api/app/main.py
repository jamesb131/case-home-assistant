import json
import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from app.services.db import get_connection
from app.services.ollama_client import get_ollama_status

from pydantic import BaseModel
from app.services.case_assistant import ask_case

from app.services.google_calendar_client import get_calendar_service
from app.services.google_calendar_client import get_calendar_error
from app.services.google_calendar_client import get_calendar_auth_status
from app.repositories.calendar_repository import (
    cancel_calendar_event,
    create_calendar_event,
    get_calendar_review_events,
    get_calendar_sources,
    get_upcoming_calendar_events,
    update_calendar_event_review_status,
)
from app.services.calendar_sync import sync_all_calendars

from app.routers.lists_router import router as lists_router

from app.services.sigenergy_client import (
    get_energy_snapshot,
    read_sigenergy_register_window,
    scan_sigenergy_register_range,
)
from app.services.sigenergy_repository import get_register_changes, insert_raw_registers
from app.services.decision_service import get_decision_summary
from app.services.system_status import get_system_status
from app.services.refresh_service import refresh_data
from app.worker import log_energy_snapshot
from app.worker import poll_gaggimate_snapshot
from app.worker import poll_news_snapshot
from app.worker import poll_roborock_snapshot
from app.worker import poll_zigbee_environment_snapshot
from app.worker import poll_zigbee_meter_snapshot
from app.services.gaggimate_client import (
    GaggimateUnavailable,
    change_mode as change_gaggimate_mode,
    list_profiles as list_gaggimate_profiles,
    select_profile as select_gaggimate_profile,
)
from app.services.home_assistant_client import (
    HomeAssistantUnavailable,
    get_home_assistant_config,
    get_home_assistant_headers,
    parse_entity_map,
)
from app.services.news_client import get_news_overview
from app.services.roborock_client import get_roborock_status, run_roborock_command
from app.services.airtouch_client import get_airtouch_status, run_airtouch_command
from app.services.yardian_client import get_yardian_status, run_yardian_command, YardianUnavailable
from app.services.zigbee_environment_service import (
    get_zigbee_environment_history,
    get_zigbee_environment_status,
)
from app.services.zigbee_meter_service import (
    get_zigbee_meter_history,
    get_zigbee_meter_status,
    set_zigbee_meter_state,
)
from app.services.zigbee_mqtt_client import ZigbeeMqttUnavailable
from app.repositories.gaggimate_repository import get_recent_gaggimate_readings
from app.repositories.news_repository import get_latest_news
import requests
import os
import re
import logging
import websocket
from urllib.parse import urljoin, urlparse, quote, parse_qsl, urlencode

from app.routers.task_templates_router import router as task_templates_router

from app.routers.tasks_router import router as tasks_router
from app.repositories.system_snapshots_repository import get_snapshot, record_heartbeat
from app.repositories.feature_suggestions_repository import get_feature_suggestions

cors_origins = [
    origin.strip()
    for origin in os.getenv("CASE_CORS_ORIGINS", "*").split(",")
    if origin.strip()
]
api_token = os.getenv("CASE_API_TOKEN")
auth_exempt_paths = {"/", "/health"}

app = FastAPI()
logger = logging.getLogger(__name__)

RADIO_STREAMS = {
    "abc": "https://live-radio01.mediahubaustralia.com/6LRW/mp3/",
    "triple-j": "https://live-radio01.mediahubaustralia.com/2TJW/mp3/",
    "nova-929": "https://playerservices.streamtheworld.com/api/livestream-redirect/NOVA_937.mp3",
}

INTERNET_MONITOR_URL = os.getenv("INTERNET_MONITOR_URL", "http://2e435b46-case-internet-monitor:8090").rstrip("/")


def get_camera_entities():
    configured = parse_entity_map(os.getenv("CASE_CAMERA_ENTITIES", ""))
    return [
        {"key": str(index), "name": name, "entity_id": entity_id}
        for index, (name, entity_id) in enumerate(configured.items())
    ]


@app.get("/cameras")
def cameras():
    return {"cameras": [{"key": item["key"], "name": item["name"]} for item in get_camera_entities()]}


@app.get("/cameras/{camera_key}/snapshot")
def camera_snapshot(camera_key: str):
    camera = next((item for item in get_camera_entities() if item["key"] == camera_key), None)
    if not camera:
        return JSONResponse({"error": "Camera is not configured."}, status_code=404)

    try:
        response = requests.get(
            f"{os.getenv('HOME_ASSISTANT_URL', '').strip().rstrip('/')}/api/camera_proxy/{camera['entity_id']}",
            headers=get_home_assistant_headers(),
            timeout=12,
        )
        response.raise_for_status()
    except (requests.RequestException, HomeAssistantUnavailable) as exc:
        return JSONResponse({"error": f"Camera snapshot unavailable: {exc}"}, status_code=503)

    return StreamingResponse(
        iter([response.content]),
        media_type=response.headers.get("content-type", "image/jpeg"),
        headers={"Cache-Control": "no-store"},
    )


def get_camera_stream_path(camera):
    config = get_home_assistant_config()
    base_url = config["url"]
    websocket_url = base_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
    socket = websocket.create_connection(f"{websocket_url}/api/websocket", timeout=12)
    try:
        auth_required = json.loads(socket.recv())
        if auth_required.get("type") != "auth_required":
            raise RuntimeError("Home Assistant websocket did not request authentication")
        socket.send(json.dumps({"type": "auth", "access_token": config["token"]}))
        auth_result = json.loads(socket.recv())
        if auth_result.get("type") != "auth_ok":
            raise RuntimeError("Home Assistant websocket authentication failed")
        socket.send(json.dumps({
            "id": 1,
            "type": "camera/stream",
            "entity_id": camera["entity_id"],
            "format": "hls",
        }))
        result = json.loads(socket.recv())
        if not result.get("success") or not result.get("result", {}).get("url"):
            raise RuntimeError(result.get("error", {}).get("message", "Home Assistant did not return a stream"))
        source_url = urljoin(base_url, result["result"]["url"])
        parsed = urlparse(source_url)
        prefix = "/api/hls/"
        if prefix not in parsed.path:
            raise RuntimeError("Home Assistant returned an unsupported stream URL")
        return parsed.path.split(prefix, 1)[1]
    finally:
        socket.close()


def get_case_api_prefix():
    configured = os.getenv("CASE_WEB_API_BASE_URL", "").strip().rstrip("/")
    if configured.startswith("http://") or configured.startswith("https://"):
        return urlparse(configured).path.rstrip("/")
    return configured


@app.get("/cameras/{camera_key}/stream")
def camera_stream(camera_key: str):
    camera = next((item for item in get_camera_entities() if item["key"] == camera_key), None)
    if not camera:
        return JSONResponse({"error": "Camera is not configured."}, status_code=404)

    try:
        stream_path = get_camera_stream_path(camera)
    except Exception as exc:
        logger.exception("Camera stream setup failed for %s", camera["entity_id"])
        return JSONResponse({"error": f"Camera stream unavailable: {exc}"}, status_code=503)

    return {"url": f"{get_case_api_prefix()}/cameras/{camera_key}/hls/{quote(stream_path, safe='/')}"}


def proxy_hls_uri(camera_key, uri, api_prefix=None, token=None):
    parsed = urlparse(uri)
    path = parsed.path
    prefix = "/api/hls/"
    if prefix not in path:
        return uri
    stream_path = path.split(prefix, 1)[1]
    proxy_path = f"{api_prefix if api_prefix is not None else get_case_api_prefix()}/cameras/{camera_key}/hls/{quote(stream_path, safe='/')}"
    query = dict(parse_qsl(parsed.query))
    if token:
        query["token"] = token
    return proxy_path + (f"?{urlencode(query)}" if query else "")


def rewrite_hls_playlist(camera_key, playlist, source_url, api_prefix=None, token=None):
    def rewrite_attribute(match):
        return f'{match.group(1)}="{proxy_hls_uri(camera_key, urljoin(source_url, match.group(2)), api_prefix, token)}"'

    lines = []
    for line in playlist.splitlines():
        if line.startswith("#"):
            line = re.sub(r'(URI)="([^"]+)"', rewrite_attribute, line)
        elif line.strip():
            line = proxy_hls_uri(camera_key, urljoin(source_url, line.strip()), api_prefix, token)
        lines.append(line)
    return "\n".join(lines) + "\n"


@app.get("/cameras/{camera_key}/hls/{stream_path:path}")
def camera_hls(camera_key: str, stream_path: str, request: Request):
    camera = next((item for item in get_camera_entities() if item["key"] == camera_key), None)
    if not camera or ".." in stream_path:
        return JSONResponse({"error": "Camera stream is not configured."}, status_code=404)

    config = get_home_assistant_config()
    source_url = f"{config['url']}/api/hls/{stream_path}"
    try:
        # Preserve LL-HLS blocking reload parameters; CASE credentials stay local.
        params = {key: value for key, value in request.query_params.items() if key != "token"}
        response = requests.get(source_url, params=params, headers=get_home_assistant_headers(), stream=True, timeout=12)
        response.raise_for_status()
        content_type = response.headers.get("content-type", "")
        if "mpegurl" in content_type or stream_path.endswith(".m3u8"):
            api_prefix = request.url.path.split("/cameras/", 1)[0]
            body = rewrite_hls_playlist(camera_key, response.text, source_url, api_prefix, request.query_params.get("token"))
            response.close()
            return StreamingResponse(iter([body.encode()]), media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-store"})

        def chunks():
            try:
                yield from response.iter_content(chunk_size=64 * 1024)
            finally:
                response.close()

        return StreamingResponse(chunks(), media_type=content_type or "video/mp4", headers={"Cache-Control": "no-store"})
    except Exception as exc:
        logger.exception("Camera HLS proxy failed for %s", camera["entity_id"])
        return JSONResponse({"error": f"Camera stream segment unavailable: {exc}"}, status_code=503)


@app.get("/cameras/{camera_key}/mjpeg")
def camera_mjpeg(camera_key: str):
    camera = next((item for item in get_camera_entities() if item["key"] == camera_key), None)
    if not camera:
        return JSONResponse({"error": "Camera is not configured."}, status_code=404)

    config = get_home_assistant_config()
    source_url = f"{config['url']}/api/camera_proxy_stream/{camera['entity_id']}?interval=1"
    try:
        response = requests.get(source_url, headers=get_home_assistant_headers(), stream=True, timeout=12)
        response.raise_for_status()
    except Exception as exc:
        logger.exception("Camera MJPEG proxy failed for %s", camera["entity_id"])
        return JSONResponse({"error": f"Camera MJPEG stream unavailable: {exc}"}, status_code=503)

    def chunks():
        try:
            yield from response.iter_content(chunk_size=64 * 1024)
        finally:
            response.close()

    return StreamingResponse(
        chunks(),
        media_type=response.headers.get("content-type", "multipart/x-mixed-replace"),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/internet-monitor/measurements")
def internet_monitor_measurements(limit: int = 500):
    try:
        response = requests.get(
            f"{INTERNET_MONITOR_URL}/api/measurements",
            params={"limit": min(max(limit, 1), 25000)},
            timeout=3,
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        return JSONResponse({"error": f"Internet monitor unavailable: {exc}"}, status_code=503)


@app.get("/internet-monitor/traces")
def internet_monitor_traces():
    try:
        response = requests.get(f"{INTERNET_MONITOR_URL}/api/traces", timeout=3)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        return JSONResponse({"error": f"Internet monitor unavailable: {exc}"}, status_code=503)


@app.get("/radio/stream")
def radio_stream(station: str = "abc"):
    stream_url = RADIO_STREAMS.get(station)
    if not stream_url:
        return JSONResponse({"error": "Unknown radio station."}, status_code=404)

    try:
        response = requests.get(
            stream_url,
            stream=True,
            timeout=(5, 15),
            allow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (CASE local radio player)",
                "Accept": "audio/mpeg,audio/aac,application/octet-stream;q=0.9,*/*;q=0.1",
                "Icy-MetaData": "0",
                "Referer": "https://www.abc.net.au/listen/",
            },
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        return JSONResponse({"error": f"Radio stream unavailable: {exc}"}, status_code=502)

    content_type = response.headers.get("content-type", "audio/mpeg").split(";", 1)[0].strip()

    def chunks():
        try:
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if chunk:
                    yield chunk
        finally:
            response.close()

    return StreamingResponse(
        chunks(),
        media_type=content_type or "audio/mpeg",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Access-Control-Allow-Origin": "*",
        },
    )

app.include_router(lists_router)

app.include_router(task_templates_router)

app.include_router(tasks_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def require_api_token(request: Request, call_next):
    if not api_token or request.method == "OPTIONS" or request.url.path in auth_exempt_paths:
        return await call_next(request)

    auth_header = request.headers.get("authorization", "")
    bearer_token = (
        auth_header.removeprefix("Bearer ").strip()
        if auth_header.startswith("Bearer ")
        else None
    )
    header_token = request.headers.get("x-case-token")
    query_token = request.query_params.get("token")
    camera_query_token = request.url.path.startswith("/cameras/") and query_token == api_token

    if bearer_token != api_token and header_token != api_token and not camera_query_token:
        return JSONResponse(
            status_code=401,
            content={"detail": "CASE API token required"},
        )

    return await call_next(request)

@app.get("/")
def root():
    return {"message": "CASE is online"}

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/system/status")
def system_status():
    record_heartbeat("api")
    return get_system_status()

@app.get("/assistant/status")
def assistant_status():
    llm = get_ollama_status()

    return {
        "available": llm["available"],
        "voice_available": llm["available"],
        "llm": llm,
    }

@app.get("/llm/status")
def llm_status():
    return get_ollama_status()

@app.get("/security/status")
def security_status():
    return {
        "api_token_configured": bool(api_token),
        "cors_origins": cors_origins,
        "cors_all_origins": "*" in cors_origins,
        "auth_exempt_paths": sorted(auth_exempt_paths),
    }

@app.get("/features/suggestions")
def feature_suggestions():
    return {
        "suggestions": get_feature_suggestions(),
    }

@app.post("/refresh/{scope}")
def refresh_scope(scope: str):
    return refresh_data(scope)

@app.get("/energy/current")
def energy_current():
    snapshot = get_snapshot("energy.latest")

    if snapshot and snapshot["status"] == "ok":
        return {
            **snapshot["payload"]["snapshot"],
            "cached": True,
            "captured_at": snapshot["captured_at"],
        }

    return get_energy_snapshot()

@app.get("/decisions/summary")
def decisions_summary():
    return get_decision_summary()

@app.post("/energy/log-now")
def log_energy_now():
    logged = log_energy_snapshot()

    return {
        "logged": True,
        "result": logged["result"],
        "snapshot": logged["snapshot"],
    }

@app.get("/energy/recent")
def get_recent_energy(date: date | None = None):
    perth = ZoneInfo("Australia/Perth")
    selected_date = date or datetime.now(perth).date()
    start_at = datetime.combine(selected_date, time.min, tzinfo=perth)
    end_at = start_at + timedelta(days=1)
    conn = get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute("""
                WITH bucketed AS (
                    SELECT
                        date_bin('5 minutes', captured_at, TIMESTAMPTZ '2000-01-01') AS bucket,
                        AVG(solar_kw) AS solar_kw,
                    AVG(house_load_kw) AS house_load_kw,
                    AVG(GREATEST(COALESCE(house_load_kw, 0) - COALESCE(ev_kw, 0), 0)) AS house_load_net_kw,
                    AVG(ev_kw) AS ev_kw,
                    AVG(grid_kw) AS grid_kw,
                    AVG(battery_soc) AS battery_soc,
                    AVG(hot_water_kw) AS hot_water_kw,
                    AVG(oven_kw) AS oven_kw,
                        MAX(house_load_kw) AS house_load_kw_max
                    FROM energy_readings
                    WHERE captured_at >= %(start_at)s
                        AND captured_at < %(end_at)s
                    GROUP BY bucket
                )
                SELECT
                    bucket,
                    solar_kw,
                    house_load_kw,
                    house_load_net_kw,
                    -house_load_net_kw AS consumption_kw,
                    ev_kw,
                    grid_kw,
                    solar_kw - house_load_net_kw - ev_kw AS net_kw,
                    battery_soc,
                    house_load_kw_max
                    ,hot_water_kw
                    ,oven_kw
                FROM bucketed
                ORDER BY bucket ASC;
            """, {"start_at": start_at, "end_at": end_at})

            rows = cur.fetchall()

            return [
                {
                    "time": r[0].isoformat(),
                    "solar_kw": float(r[1] or 0),
                    "house_load_kw": float(r[2] or 0),
                    "house_load_net_kw": float(r[3] or 0),
                    "consumption_kw": float(r[4] or 0),
                    "ev_kw": float(r[5] or 0),
                    "grid_kw": float(r[6] or 0),
                    "net_kw": float(r[7] or 0),
                    "battery_soc": float(r[8] or 0),
                    "house_load_kw_max": float(r[9] or 0),
                    "hot_water_kw": float(r[10] or 0),
                    "oven_kw": float(r[11] or 0),
                }
                for r in rows
            ]

    finally:
        conn.close()

from app.services.weather_client import get_weather_summary

@app.get("/weather/summary")
def weather_summary():
    snapshot = get_snapshot("weather.summary")

    if snapshot and snapshot["status"] == "ok":
        return {
            **snapshot["payload"],
            "cached": True,
            "captured_at": snapshot["captured_at"],
        }

    return get_weather_summary()

@app.get("/energy/today-summary")
def get_energy_today_summary(date: date | None = None):
    perth = ZoneInfo("Australia/Perth")
    selected_date = date or datetime.now(perth).date()
    start_at = datetime.combine(selected_date, time.min, tzinfo=perth)
    end_at = start_at + timedelta(days=1)
    conn = get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute("""
                WITH readings AS (
                    SELECT
                        captured_at,
                        solar_kw,
                        house_load_kw,
                        ev_kw,
                        ev_total_kwh,
                        grid_kw,
                        LEAD(captured_at) OVER (ORDER BY captured_at) AS next_at
                    FROM energy_readings
                    WHERE captured_at >= %(start_at)s
                        AND captured_at < %(end_at)s
                )
                SELECT
                    COALESCE(SUM(
                        CASE
                            WHEN grid_kw > 0 AND next_at IS NOT NULL
                            THEN grid_kw * EXTRACT(EPOCH FROM (next_at - captured_at)) / 3600
                            ELSE 0
                        END
                    ), 0) AS grid_import_kwh
                    ,
                    COALESCE(SUM(
                        CASE
                            WHEN solar_kw > 0 AND next_at IS NOT NULL
                            THEN solar_kw * EXTRACT(EPOCH FROM (next_at - captured_at)) / 3600
                            ELSE 0
                        END
                    ), 0) AS solar_kwh,
                    COALESCE(SUM(
                        CASE
                            WHEN GREATEST(COALESCE(house_load_kw, 0) - COALESCE(ev_kw, 0), 0) > 0 AND next_at IS NOT NULL
                            THEN GREATEST(COALESCE(house_load_kw, 0) - COALESCE(ev_kw, 0), 0) * EXTRACT(EPOCH FROM (next_at - captured_at)) / 3600
                            ELSE 0
                        END
                    ), 0) AS house_load_net_kwh,
                    COALESCE(SUM(
                        CASE
                            WHEN house_load_kw > 0 AND next_at IS NOT NULL
                            THEN house_load_kw * EXTRACT(EPOCH FROM (next_at - captured_at)) / 3600
                            ELSE 0
                        END
                    ), 0) AS house_load_total_kwh,
                    COALESCE(
                        GREATEST(MAX(ev_total_kwh) - MIN(ev_total_kwh), 0),
                        SUM(
                            CASE
                                WHEN ev_kw > 0 AND next_at IS NOT NULL
                                THEN ev_kw * EXTRACT(EPOCH FROM (next_at - captured_at)) / 3600
                                ELSE 0
                            END
                        ),
                        0
                    ) AS ev_charge_kwh,
                    (
                        SELECT ev_kw
                        FROM energy_readings
                        WHERE captured_at >= %(start_at)s
                            AND captured_at < %(end_at)s
                            AND ev_kw IS NOT NULL
                        ORDER BY captured_at DESC
                        LIMIT 1
                    ) AS latest_ev_kw,
                    (
                        SELECT ev_total_kwh
                        FROM energy_readings
                        WHERE captured_at >= %(start_at)s
                            AND captured_at < %(end_at)s
                            AND ev_total_kwh IS NOT NULL
                        ORDER BY captured_at DESC
                        LIMIT 1
                    ) AS latest_ev_total_kwh
                FROM readings;
            """, {"start_at": start_at, "end_at": end_at})

            row = cur.fetchone()

            return {
                "grid_import_kwh": round(float(row[0]), 2),
                "solar_kwh": round(float(row[1]), 2),
                "house_load_kwh": round(float(row[2]), 2),
                "house_load_net_kwh": round(float(row[2]), 2),
                "house_load_total_kwh": round(float(row[3]), 2),
                "ev_charge_kwh": round(float(row[4]), 2),
                "metered_device_kwh": round(float(row[4]), 2),
                "ev_kw": round(float(row[5]), 2) if row[5] is not None else None,
                "ev_charging": bool(row[5] is not None and float(row[5]) >= 0.3),
                "ev_total_kwh": round(float(row[6]), 2) if row[6] is not None else None,
                "ev_status": "smart_port" if row[5] is not None else "not_recorded",
            }

    finally:
        conn.close()

@app.get("/energy/flow-summary")
def get_energy_flow_summary(period: str = "today"):
    allowed_periods = {"now", "today", "yesterday", "week"}
    selected_period = period if period in allowed_periods else "today"
    perth = ZoneInfo("Australia/Perth")
    now_local = datetime.now(perth)

    if selected_period == "yesterday":
        start_local = datetime.combine(now_local.date() - timedelta(days=1), time.min, tzinfo=perth)
        end_local = datetime.combine(now_local.date(), time.min, tzinfo=perth)
    elif selected_period == "week":
        monday = now_local.date() - timedelta(days=now_local.weekday())
        start_local = datetime.combine(monday, time.min, tzinfo=perth)
        end_local = now_local
    else:
        start_local = datetime.combine(now_local.date(), time.min, tzinfo=perth)
        end_local = now_local

    conn = get_connection()

    try:
        with conn.cursor() as cur:
            if selected_period == "now":
                cur.execute("""
                    SELECT
                        captured_at,
                        COALESCE(solar_kw, 0),
                        COALESCE(house_load_kw, 0),
                        COALESCE(ev_kw, 0),
                        COALESCE(grid_kw, 0),
                        COALESCE(battery_kw, 0),
                        battery_soc,
                        COALESCE(hot_water_kw, 0),
                        COALESCE(oven_kw, 0)
                    FROM energy_readings
                    ORDER BY captured_at DESC
                    LIMIT 1;
                """)
                row = cur.fetchone()

                if not row:
                    return {
                        "period": selected_period,
                        "unit": "kW",
                        "source": "latest",
                        "captured_at": None,
                        "values": {},
                    }

                battery_kw = float(row[5] or 0)
                grid_kw = float(row[4] or 0)
                home_load_total = float(row[2] or 0)
                ev_load = float(row[3] or 0)
                home_load_net = max(home_load_total - ev_load, 0)
                hot_water_kw = max(float(row[7] or 0), 0)
                oven_kw = max(float(row[8] or 0), 0)

                return {
                    "period": selected_period,
                    "unit": "kW",
                    "source": "latest",
                    "captured_at": row[0].isoformat(),
                    "values": {
                        "solar": round(float(row[1] or 0), 2),
                        "home_load": round(home_load_net, 2),
                        "home_load_net": round(home_load_net, 2),
                        "home_load_total": round(home_load_total, 2),
                        "ev": round(ev_load, 2),
                        "metered_devices": round(ev_load, 2),
                        "grid_import": round(max(grid_kw, 0), 2),
                        "grid_export": round(max(-grid_kw, 0), 2),
                        "battery_charge": round(max(battery_kw, 0), 2),
                        "battery_discharge": round(max(-battery_kw, 0), 2),
                        "battery_soc": round(float(row[6]), 1) if row[6] is not None else None,
                        "hot_water": round(hot_water_kw, 3),
                        "oven": round(oven_kw, 3),
                    },
                }

            cur.execute("""
                WITH readings AS (
                    SELECT
                        captured_at,
                        COALESCE(solar_kw, 0) AS solar_kw,
                        COALESCE(house_load_kw, 0) AS house_load_kw,
                        COALESCE(ev_kw, 0) AS ev_kw,
                        COALESCE(grid_kw, 0) AS grid_kw,
                        COALESCE(battery_kw, 0) AS battery_kw,
                        COALESCE(hot_water_kw, 0) AS hot_water_kw,
                        COALESCE(oven_kw, 0) AS oven_kw,
                        LEAD(captured_at) OVER (ORDER BY captured_at) AS next_at
                    FROM energy_readings
                    WHERE captured_at >= %(start_at)s
                        AND captured_at < %(end_at)s
                ),
                intervals AS (
                    SELECT
                        solar_kw,
                        house_load_kw,
                        ev_kw,
                        grid_kw,
                        battery_kw,
                        hot_water_kw,
                        oven_kw,
                        LEAST(EXTRACT(EPOCH FROM (next_at - captured_at)), 1800) / 3600 AS hours
                    FROM readings
                    WHERE next_at IS NOT NULL
                )
                SELECT
                    COALESCE(SUM(GREATEST(solar_kw, 0) * hours), 0) AS solar_kwh,
                    COALESCE(SUM(GREATEST(house_load_kw - ev_kw, 0) * hours), 0) AS home_load_net_kwh,
                    COALESCE(SUM(GREATEST(house_load_kw, 0) * hours), 0) AS home_load_total_kwh,
                    COALESCE(SUM(GREATEST(ev_kw, 0) * hours), 0) AS ev_kwh,
                    COALESCE(SUM(GREATEST(grid_kw, 0) * hours), 0) AS grid_import_kwh,
                    COALESCE(SUM(GREATEST(-grid_kw, 0) * hours), 0) AS grid_export_kwh,
                    COALESCE(SUM(GREATEST(battery_kw, 0) * hours), 0) AS battery_charge_kwh,
                    COALESCE(SUM(GREATEST(-battery_kw, 0) * hours), 0) AS battery_discharge_kwh
                    ,COALESCE(SUM(GREATEST(hot_water_kw, 0) * hours), 0) AS hot_water_kwh
                    ,COALESCE(SUM(GREATEST(oven_kw, 0) * hours), 0) AS oven_kwh
                FROM intervals;
            """, {"start_at": start_local, "end_at": end_local})

            row = cur.fetchone()

            return {
                "period": selected_period,
                "unit": "kWh",
                "source": "energy_readings",
                "start_at": start_local.isoformat(),
                "end_at": end_local.isoformat(),
                "values": {
                    "solar": round(float(row[0] or 0), 2),
                    "home_load": round(float(row[1] or 0), 2),
                    "home_load_net": round(float(row[1] or 0), 2),
                    "home_load_total": round(float(row[2] or 0), 2),
                    "ev": round(float(row[3] or 0), 2),
                    "metered_devices": round(float(row[3] or 0), 2),
                    "grid_import": round(float(row[4] or 0), 2),
                    "grid_export": round(float(row[5] or 0), 2),
                    "battery_charge": round(float(row[6] or 0), 2),
                    "battery_discharge": round(float(row[7] or 0), 2),
                    "hot_water": round(float(row[8] or 0), 2),
                    "oven": round(float(row[9] or 0), 2),
                },
            }

    finally:
        conn.close()

@app.get("/energy/sigenergy/register-changes")
def sigenergy_register_changes(minutes: int = 30, limit: int = 40):
    bounded_minutes = max(2, min(minutes, 240))
    bounded_limit = max(1, min(limit, 200))

    return {
        "minutes": bounded_minutes,
        "changes": get_register_changes(
            minutes=bounded_minutes,
            limit=bounded_limit,
        ),
    }

@app.post("/energy/sigenergy/scan")
def sigenergy_scan(
    device_id: int = 247,
    start: int = 32000,
    end: int = 32150,
    limit: int = 200,
    register_kind: str = "input",
    host: str | None = None,
    port: int | None = None,
):
    bounded_start = max(0, start)
    bounded_end = max(bounded_start, min(end, bounded_start + 500))
    bounded_limit = max(1, min(limit, 500))
    bounded_port = max(1, min(port, 65535)) if port is not None else None
    bounded_register_kind = (
        "holding"
        if register_kind == "holding"
        else "input"
    )

    readings = scan_sigenergy_register_range(
        device_id=device_id,
        start=bounded_start,
        end=bounded_end,
        max_results=bounded_limit,
        register_kind=bounded_register_kind,
        host=host,
        port=bounded_port,
    )
    insert_raw_registers(readings)

    return {
        "device_id": device_id,
        "host": host,
        "port": bounded_port,
        "start": bounded_start,
        "end": bounded_end,
        "register_kind": bounded_register_kind,
        "stored": len(readings),
        "readings": readings,
    }

@app.get("/energy/sigenergy/register-window")
def sigenergy_register_window(
    device_id: int,
    start: int,
    end: int,
    register_kind: str = "input",
    host: str | None = None,
    port: int | None = None,
):
    bounded_start = max(0, start)
    bounded_end = max(bounded_start, min(end, bounded_start + 80))
    bounded_port = max(1, min(port, 65535)) if port is not None else None
    bounded_register_kind = (
        "holding"
        if register_kind == "holding"
        else "input"
    )

    return {
        "device_id": device_id,
        "host": host,
        "port": bounded_port,
        "start": bounded_start,
        "end": bounded_end,
        "register_kind": bounded_register_kind,
        "rows": read_sigenergy_register_window(
            device_id=device_id,
            start=bounded_start,
            end=bounded_end,
            register_kind=bounded_register_kind,
            host=host,
            port=bounded_port,
        ),
    }

class CaseAskRequest(BaseModel):
    message: str

class GaggimateProfileSelectRequest(BaseModel):
    profile_id: str

class GaggimateModeRequest(BaseModel):
    mode: str

class RoborockCommandRequest(BaseModel):
    command: str
    route: str | None = None

class AirtouchCommandRequest(BaseModel):
    command: str
    fan_mode: str | None = None
    mode: str | None = None
    zone: str | None = None
    target_temperature: float | None = None


class YardianCommandRequest(BaseModel):
    command: str
    zone_id: int | None = None
    duration_minutes: int = 5


@app.get("/iot/yardian/status")
def yardian_status():
    return get_yardian_status()


@app.get("/iot/hot-water/status")
def hot_water_status():
    snapshot = get_snapshot("iot.hot_water")
    if not snapshot:
        return {"enabled": False, "reason": "Smart extensions have not started yet"}
    payload = dict(snapshot.get("payload") or {})
    payload["captured_at"] = snapshot["captured_at"]
    return payload


@app.post("/iot/yardian/command")
def yardian_command(request: YardianCommandRequest):
    try:
        return run_yardian_command(request.command, request.zone_id, request.duration_minutes)
    except YardianUnavailable as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)

class CalendarEventRequest(BaseModel):
    title: str
    start: str
    end: str | None = None
    is_all_day: bool = False
    description: str | None = None
    location: str | None = None
    category: str | None = None
    audience: str | None = None

class CalendarReviewRequest(BaseModel):
    status: str

class ZigbeeMeterCommandRequest(BaseModel):
    device_name: str
    state: str

@app.post("/case/ask")
def case_ask(request: CaseAskRequest):
    return ask_case(request.message)

@app.get("/iot/gaggimate/status")
def gaggimate_status():
    snapshot = get_snapshot("iot.gaggimate")

    if snapshot:
        return {
            **snapshot["payload"]["snapshot"],
            "cached": True,
            "captured_at": snapshot["captured_at"],
            "status": snapshot["status"],
            "snapshot_error": snapshot["error"],
        }

    result = poll_gaggimate_snapshot()
    return {
        **result["payload"]["snapshot"],
        "cached": False,
        "captured_at": result["captured_at"],
        "status": result["status"],
        "snapshot_error": result["error"],
    }

@app.post("/iot/gaggimate/refresh")
def refresh_gaggimate_status():
    result = poll_gaggimate_snapshot()
    return {
        **result["payload"]["snapshot"],
        "cached": False,
        "captured_at": result["captured_at"],
        "status": result["status"],
        "snapshot_error": result["error"],
    }

@app.get("/iot/gaggimate/readings")
def gaggimate_readings(limit: int = 120):
    bounded_limit = max(1, min(limit, 500))
    return {"readings": get_recent_gaggimate_readings(limit=bounded_limit)}

@app.get("/iot/gaggimate/profiles")
def gaggimate_profiles():
    try:
        return {"profiles": list_gaggimate_profiles()}
    except GaggimateUnavailable as exc:
        return JSONResponse(
            status_code=503,
            content={"profiles": [], "error": str(exc)},
        )

@app.post("/iot/gaggimate/profiles/select")
def gaggimate_select_profile(request: GaggimateProfileSelectRequest):
    try:
        result = select_gaggimate_profile(request.profile_id)
        poll_gaggimate_snapshot()
        return result
    except GaggimateUnavailable as exc:
        return JSONResponse(
            status_code=503,
            content={"selected": False, "error": str(exc)},
        )

@app.post("/iot/gaggimate/mode")
def gaggimate_change_mode(request: GaggimateModeRequest):
    try:
        result = change_gaggimate_mode(request.mode)
        poll_gaggimate_snapshot()
        return result
    except GaggimateUnavailable as exc:
        return JSONResponse(
            status_code=503,
            content={"changed": False, "error": str(exc)},
        )

@app.get("/iot/roborock/status")
def roborock_status():
    snapshot = get_snapshot("iot.roborock")

    if snapshot:
        return {
            **snapshot["payload"]["snapshot"],
            "cached": True,
            "captured_at": snapshot["captured_at"],
            "status": snapshot["status"],
            "snapshot_error": snapshot["error"],
        }

    result = poll_roborock_snapshot()
    return {
        **result["payload"]["snapshot"],
        "cached": False,
        "captured_at": result["captured_at"],
        "status": result["status"],
        "snapshot_error": result["error"],
    }

@app.post("/iot/roborock/refresh")
def refresh_roborock_status():
    result = poll_roborock_snapshot()
    return {
        **result["payload"]["snapshot"],
        "cached": False,
        "captured_at": result["captured_at"],
        "status": result["status"],
        "snapshot_error": result["error"],
    }

@app.post("/iot/roborock/command")
def roborock_command(request: RoborockCommandRequest):
    try:
        return run_roborock_command(request.command, route=request.route)
    except HomeAssistantUnavailable as exc:
        return JSONResponse(
            status_code=503,
            content={
                "ok": False,
                "command": request.command,
                "route": request.route,
                "error": str(exc),
                "status": get_roborock_status(),
            },
        )

@app.get("/iot/airtouch/status")
def airtouch_status():
    return get_airtouch_status()

@app.post("/iot/airtouch/refresh")
def refresh_airtouch_status():
    return get_airtouch_status()

@app.post("/iot/airtouch/command")
def airtouch_command(request: AirtouchCommandRequest):
    try:
        return run_airtouch_command(
            request.command,
            mode=request.mode,
            zone=request.zone,
            target_temperature=request.target_temperature,
            fan_mode=request.fan_mode,
        )
    except HomeAssistantUnavailable as exc:
        return JSONResponse(
            status_code=503,
            content={
                "ok": False,
                "command": request.command,
                "mode": request.mode,
                "zone": request.zone,
                "target_temperature": request.target_temperature,
                "error": str(exc),
                "status": get_airtouch_status(),
            },
        )

@app.get("/iot/zigbee/meters")
def zigbee_meter_status():
    snapshot = get_snapshot("iot.zigbee_meters")
    status = get_zigbee_meter_status()
    snapshot_payload = snapshot["payload"] if snapshot else {}

    return {
        **status,
        "snapshot_status": snapshot["status"] if snapshot else "unknown",
        "captured_at": snapshot["captured_at"] if snapshot else None,
        "snapshot_error": snapshot["error"] if snapshot else None,
        "snapshot_devices": snapshot_payload.get("devices") if snapshot_payload else None,
        "snapshot_readings": snapshot_payload.get("readings") if snapshot_payload else None,
        "snapshot_errors": snapshot_payload.get("errors") if snapshot_payload else None,
    }

@app.post("/iot/zigbee/meters/refresh")
def refresh_zigbee_meter_status():
    return poll_zigbee_meter_snapshot()

@app.get("/iot/zigbee/meters/{device_name}/readings")
def zigbee_meter_readings(device_name: str, limit: int = 120):
    bounded_limit = max(1, min(limit, 1000))
    return get_zigbee_meter_history(device_name, limit=bounded_limit)

@app.post("/iot/zigbee/meters/command")
def zigbee_meter_command(request: ZigbeeMeterCommandRequest):
    try:
        return set_zigbee_meter_state(request.device_name, request.state)
    except ZigbeeMqttUnavailable as exc:
        return JSONResponse(
            status_code=503,
            content={
                "ok": False,
                "device_name": request.device_name,
                "state": request.state,
                "error": str(exc),
            },
        )

@app.get("/iot/zigbee/environment")
def zigbee_environment_status():
    status = get_zigbee_environment_status()
    if status.get("source") == "home_assistant":
        return status
    snapshot = get_snapshot("iot.zigbee_environment")
    snapshot_payload = snapshot["payload"] if snapshot else {}

    return {
        **status,
        "snapshot_status": snapshot["status"] if snapshot else "unknown",
        "captured_at": snapshot["captured_at"] if snapshot else None,
        "snapshot_error": snapshot["error"] if snapshot else None,
        "snapshot_devices": snapshot_payload.get("devices") if snapshot_payload else None,
        "snapshot_readings": snapshot_payload.get("readings") if snapshot_payload else None,
        "snapshot_errors": snapshot_payload.get("errors") if snapshot_payload else None,
    }

@app.post("/iot/zigbee/environment/refresh")
def refresh_zigbee_environment_status():
    from app.services.home_assistant_client import get_home_assistant_config
    if get_home_assistant_config()["configured"]:
        return get_zigbee_environment_status()
    return poll_zigbee_environment_snapshot()

@app.get("/iot/zigbee/environment/{device_name}/readings")
def zigbee_environment_readings(device_name: str, hours: int = 24, limit: int = 20000):
    bounded_hours = max(1, min(hours, 168))
    bounded_limit = max(1, min(limit, 20000))
    return get_zigbee_environment_history(device_name, hours=bounded_hours, limit=bounded_limit)

@app.get("/news/latest")
def news_latest(limit: int = 20):
    bounded_limit = max(1, min(limit, 50))
    return {"items": get_latest_news(limit=bounded_limit)}

@app.post("/news/refresh")
def news_refresh():
    snapshot = poll_news_snapshot()
    return {
        **snapshot["payload"],
        "cached": False,
        "captured_at": snapshot["captured_at"],
        "status": snapshot["status"],
        "snapshot_error": snapshot["error"],
    }

@app.get("/news/summary")
def news_summary(limit: int = 8):
    bounded_limit = max(1, min(limit, 20))
    return get_news_overview(limit=bounded_limit)

@app.get("/calendar/upcoming")
def calendar_upcoming(days: int = 30, max_results: int = 50):
    events = get_upcoming_calendar_events(days=days, max_results=max_results)
    sources = get_calendar_sources()
    last_error = next((source["last_error"] for source in sources if source["last_error"]), None)

    if events or sources:
        return {
            "events": events,
            "calendar_available": True,
            "local_store_available": True,
            "sources": sources,
            "error": last_error,
        }

    snapshot = get_snapshot("calendar.upcoming")

    if snapshot:
        payload = snapshot["payload"]

        return {
            **payload,
            "cached": True,
            "captured_at": snapshot["captured_at"],
            "error": snapshot["error"],
        }

    result = sync_all_calendars(days=max(days, 30), max_results=max(max_results, 50))

    if not result["calendar_available"] and not result["events"]:
        return {
            "events": [],
            "calendar_available": False,
            "local_store_available": True,
            "sources": get_calendar_sources(),
            "error": result["error"] or get_calendar_error(),
        }

    return {
        "events": result["events"][:max_results],
        "calendar_available": result["calendar_available"],
        "local_store_available": True,
        "sources": get_calendar_sources(),
        "error": result["error"],
    }

@app.get("/calendar/list")
def calendar_list():
    service = get_calendar_service()

    if not service:
        return {
            "calendars": [],
            "calendar_available": False,
            "error": get_calendar_error(),
        }

    try:
        result = service.calendarList().list().execute()
    except Exception as exc:
        return {
            "calendars": [],
            "calendar_available": False,
            "error": f"Google calendar list failed: {exc}",
        }

    return {
        "calendar_available": True,
        "calendars": [
            {
                "id": calendar.get("id"),
                "summary": calendar.get("summary"),
                "primary": calendar.get("primary", False),
            }
            for calendar in result.get("items", [])
        ]
    }

@app.get("/calendar/sources")
def calendar_sources():
    return {"sources": get_calendar_sources()}

@app.get("/calendar/review")
def calendar_review(status: str = "pending", days: int = 180, max_results: int = 100):
    allowed_statuses = {"pending", "approved", "ignored"}
    review_status = status if status in allowed_statuses else "pending"
    return {
        "events": get_calendar_review_events(
            status=review_status,
            days=max(1, min(days, 365)),
            max_results=max(1, min(max_results, 200)),
        ),
        "status": review_status,
    }

@app.post("/calendar/events")
def calendar_event_create(request: CalendarEventRequest):
    event = create_calendar_event(
        title=request.title.strip() or "Untitled event",
        start=request.start,
        end=request.end,
        is_all_day=request.is_all_day,
        description=request.description,
        location=request.location,
        category=request.category,
        audience=request.audience,
    )

    return {
        "created": True,
        "event": event,
    }

@app.delete("/calendar/events/{event_id}")
def calendar_event_delete(event_id: str):
    deleted = cancel_calendar_event(event_id)

    if not deleted:
        return JSONResponse(
            status_code=404,
            content={"deleted": False, "error": "Calendar event not found."},
        )

    return {"deleted": True, "event_id": event_id}

@app.post("/calendar/events/{event_id}/review")
def calendar_event_review(event_id: str, request: CalendarReviewRequest):
    allowed_statuses = {"pending", "approved", "ignored"}

    if request.status not in allowed_statuses:
        return JSONResponse(
            status_code=400,
            content={"updated": False, "error": "Review status must be pending, approved, or ignored."},
        )

    updated = update_calendar_event_review_status(event_id, request.status)

    if not updated:
        return JSONResponse(
            status_code=404,
            content={"updated": False, "error": "Calendar event not found."},
        )

    return {"updated": True, "event_id": event_id, "status": request.status}

@app.post("/calendar/refresh")
def calendar_refresh():
    result = sync_all_calendars(days=60, max_results=100)

    return {
        **result,
        "sources": get_calendar_sources(),
    }

@app.get("/calendar/auth-status")
def calendar_auth_status():
    return get_calendar_auth_status()
