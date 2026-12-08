import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from app.services import home_assistant_client as ha
from app.services import home_assistant_environment as env
from app.services import zigbee_environment_service as service


def sensor(metric, value, stamp=None, unit=None):
    return {"entity_id": f"sensor.jc_bedroom_temp_sensor_{metric}", "state": str(value),
            "last_updated": stamp or "2026-12-08T04:00:00+00:00",
            "attributes": {"unit_of_measurement": unit}}


class EnvironmentHistoryTests(unittest.TestCase):
    def setUp(self):
        self.settings = patch.dict(os.environ, {"HOME_ASSISTANT_ENVIRONMENT_ENTITIES": "{}"})
        self.settings.start()
        self.addCleanup(self.settings.stop)

    def test_current_values_use_sensor_timestamps_and_both_metrics(self):
        states = [sensor("temperature", 26.4), sensor("humidity", 48.2)]
        reading = env.get_room_reading("James & Chris", "JC_bedroom_temp_sensor", states)
        self.assertEqual(reading["temperature_c"], 26.4)
        self.assertEqual(reading["humidity_percent"], 48.2)
        self.assertEqual(reading["payload_at"], states[0]["last_updated"])

    def test_renamed_entities_can_be_mapped_without_guessing_other_rooms(self):
        states = [{**sensor("temperature", 22), "entity_id": "sensor.renamed"}]
        with self.assertRaises(ha.HomeAssistantUnavailable):
            env.resolve_sensors("James & Chris", "JC_bedroom_temp_sensor", states)
        with patch.dict(os.environ, {"HOME_ASSISTANT_ENVIRONMENT_ENTITIES": '{"James & Chris":{"temperature":"sensor.renamed"}}'}):
            self.assertEqual(env.resolve_sensors("James & Chris", "JC_bedroom_temp_sensor", states)["temperature_c"]["entity_id"], "sensor.renamed")

    def test_history_keeps_dense_changes_and_independent_metric_times(self):
        start = datetime.now(timezone.utc) - timedelta(hours=2)
        temperature = [{"entity_id": sensor("temperature", 0)["entity_id"], "state": 22,
                        "last_changed": start.isoformat()}]
        for i in range(1, 1001):
            temperature.append({"state": 22 + i / 1000, "last_changed": (start + timedelta(seconds=i)).isoformat()})
        humidity = [{"entity_id": sensor("humidity", 0)["entity_id"], "state": 50,
                     "last_changed": (start + timedelta(milliseconds=500)).isoformat()}]
        with patch.object(env, "sensor_states", return_value=[sensor("temperature", 23), sensor("humidity", 50)]), patch.object(env, "get_entity_history", return_value=[temperature, humidity]):
            result = env.get_room_history("James & Chris", "JC_bedroom_temp_sensor", 24)
        rows = result["readings"]
        self.assertEqual(len(rows), 1002)
        self.assertIsNone(rows[0]["humidity_percent"])
        self.assertEqual(rows[1]["temperature_c"], 22)
        self.assertEqual(rows[-1]["temperature_c"], 23)
        self.assertEqual(rows[-1]["humidity_percent"], 50)

    def test_unavailable_history_breaks_metric_instead_of_filling_zero(self):
        stamp = datetime.now(timezone.utc) - timedelta(hours=1)
        states = [sensor("temperature", 23)]
        history = [[{"entity_id": states[0]["entity_id"], "state": "23", "last_changed": stamp.isoformat()},
                    {"state": "unavailable", "last_changed": (stamp + timedelta(minutes=1)).isoformat()},
                    {"state": "24", "last_changed": (stamp + timedelta(minutes=2)).isoformat()}]]
        with patch.object(env, "sensor_states", return_value=states), patch.object(env, "get_entity_history", return_value=history):
            rows = env.get_room_history("James & Chris", "JC_bedroom_temp_sensor", 24)["readings"]
        self.assertEqual([row["temperature_c"] for row in rows], [23, None, 24])

    def test_nonfinite_and_fahrenheit_values(self):
        for value in ["unknown", "nan", "inf", None]:
            self.assertIsNone(env.numeric_state(value, "temperature_c"))
        self.assertEqual(env.numeric_state("77", "temperature_c", {"unit_of_measurement": "°F"}), 25)

    def test_failed_ha_history_returns_explicit_fallback_and_error(self):
        with patch.object(service, "get_home_assistant_config", return_value={"configured": True}), patch.object(service, "get_zigbee_mqtt_config", return_value={"environment_devices": {"Bedroom": "bedroom"}}), patch.object(service, "get_room_history", side_effect=ha.HomeAssistantUnavailable("offline")), patch.object(service, "get_recent_zigbee_environment_readings", return_value=[{"temperature_c": 22}]):
            result = service.get_zigbee_environment_history("Bedroom")
        self.assertEqual(result["source"], "case_database")
        self.assertEqual(result["history_error"], "offline")
        self.assertEqual(len(result["readings"]), 1)

    def test_successful_ha_status_avoids_mqtt_and_database_reads(self):
        with patch.object(service, "get_home_assistant_config", return_value={"configured": True}), patch.object(service, "get_zigbee_mqtt_config", return_value={"environment_configured": True, "environment_devices": {"Bedroom": "JC_bedroom_temp_sensor"}}), patch.object(service, "sensor_states", return_value=[sensor("temperature", 26.4)]), patch.object(service, "read_zigbee_environment") as mqtt, patch.object(service, "get_latest_zigbee_environment_readings") as db:
            result = service.poll_zigbee_environment()
        self.assertTrue(result["ok"])
        self.assertEqual(result["readings"][0]["temperature_c"], 26.4)
        mqtt.assert_not_called()
        db.assert_not_called()

    def test_history_request_uses_filtered_recorder_api(self):
        response = Mock()
        response.json.return_value = []
        now = datetime.now(timezone.utc)
        with patch.dict(os.environ, {"HOME_ASSISTANT_URL": "http://ha", "HOME_ASSISTANT_TOKEN": "test-token"}), patch.object(ha.requests, "get", return_value=response) as get:
            ha.get_entity_history(["sensor.temperature", "sensor.humidity"], now - timedelta(days=1), now)
        self.assertIn("/api/history/period/", get.call_args.args[0])
        self.assertEqual(get.call_args.kwargs["params"]["filter_entity_id"], "sensor.temperature,sensor.humidity")
        self.assertEqual(get.call_args.kwargs["params"]["significant_changes_only"], "0")


if __name__ == "__main__":
    unittest.main()
