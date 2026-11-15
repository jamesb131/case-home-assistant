import asyncio
import json
import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

from app.case.handlers.household_handler import get_bin_schedule, get_extra_bin
from app.services import airtouch_client as ac
from app.services import gaggimate_client as coffee
from app.services import hot_water_service as hw
from app.services import yardian_client as yard

PERTH = ZoneInfo('Australia/Perth')


class BinsTests(unittest.TestCase):
    def test_confirmed_rotation_continues_across_53_week_year(self):
        anchor = date(2026, 11, 17)
        for week in range(15):
            self.assertEqual(get_extra_bin(anchor + timedelta(weeks=week)),
                             'green organics' if week % 2 == 0 else 'yellow recycling')

    def test_monday_and_tuesday_rollover(self):
        for stamp in ['2026-11-16T15:00:00+08:00', '2026-11-17T06:00:00+08:00']:
            schedule = get_bin_schedule(datetime.fromisoformat(stamp))
            self.assertEqual(schedule['pickup_date'], date(2026, 11, 17))
            self.assertEqual(schedule['put_out_date'], date(2026, 11, 16))
        self.assertEqual(get_bin_schedule(datetime(2026, 11, 17, 12, tzinfo=PERTH))['pickup_date'], date(2026, 11, 24))


class CoffeeTests(unittest.TestCase):
    def test_split_state_and_temperature_are_merged_in_either_order(self):
        frames = [{'tp': 'evt:status', 'm': 0, 'p': 'Double'}, {'tp': 'evt:status', 'ct': 28, 'tt': 0, 'pr': 0}]
        for sequence in (frames, list(reversed(frames))):
            socket = Mock()
            socket.recv.side_effect = [json.dumps(frame) for frame in sequence]
            with patch.object(coffee, 'create_connection', return_value=socket):
                result = coffee.get_gaggimate_status()
            self.assertEqual(result['current_temp_c'], 28)
            self.assertEqual(result['mode_label'], 'Standby')
            self.assertEqual(result['target_temp_c'], 0)
            socket.close.assert_called_once()

    def test_unrelated_messages_do_not_extend_deadline(self):
        socket = Mock()
        socket.recv.return_value = json.dumps({'tp': 'evt:other'})
        with patch.object(coffee, 'create_connection', return_value=socket), patch.object(coffee.time, 'monotonic', side_effect=[0, 1, 100]):
            with self.assertRaises(coffee.GaggimateUnavailable):
                coffee.get_gaggimate_status()
        socket.close.assert_called_once()


class AirTouchTests(unittest.TestCase):
    def test_direct_fan_uses_reported_supported_speeds(self):
        from enum import Enum
        class Speed(Enum):
            LOW = 1
            HIGH = 2
        aircon = SimpleNamespace(supported_fan_speeds=[Speed.LOW], set_fan_speed=AsyncMock())
        async def connected(config, callback):
            return await callback(SimpleNamespace(air_conditioners=[aircon]), SimpleNamespace(AcFanSpeed=Speed))
        with patch.object(ac, 'with_direct_airtouch', side_effect=connected):
            asyncio.run(ac.write_direct_airtouch_command({}, 'set_fan_mode', fan_mode='low'))
            with self.assertRaises(ac.HomeAssistantUnavailable):
                asyncio.run(ac.write_direct_airtouch_command({}, 'set_fan_mode', fan_mode='high'))
        aircon.set_fan_speed.assert_awaited_once_with(Speed.LOW)


class HotWaterTests(unittest.TestCase):
    def decide(self, time, soc=100, grid=-4, hot_water=0, sunny=True, on=False):
        return hw.hot_water_decision(datetime.fromisoformat(f'2026-11-15T{time}:00+08:00'),
            {'battery_soc': soc, 'solar_kw': 5, 'grid_kw': grid, 'hot_water_kw': hot_water}, sunny, on)

    def test_morning_threshold_and_forecast(self):
        self.assertTrue(self.decide('07:00', soc=60)[0])
        self.assertFalse(self.decide('07:00', soc=59)[0])
        self.assertFalse(self.decide('07:00', sunny=False)[0])
        self.assertFalse(self.decide('06:59')[0])
        self.assertFalse(self.decide('07:00', grid=-1)[0])

    def test_daytime_is_left_to_shelly_and_evening_has_hard_limit(self):
        self.assertIsNone(self.decide('08:00')[0])
        self.assertIsNone(self.decide('17:09')[0])
        self.assertTrue(self.decide('17:30')[0])
        self.assertFalse(self.decide('17:30', soc=80)[0])
        self.assertFalse(self.decide('18:00')[0])
        self.assertFalse(self.decide('23:00')[0])

    def test_heating_consumption_is_added_back_to_headroom(self):
        self.assertTrue(self.decide('17:30', grid=-0.2, hot_water=3.6, on=True)[0])
        self.assertFalse(self.decide('17:30', grid=2, hot_water=3.6, on=True)[0])

    def test_bad_readings_cannot_turn_on(self):
        now = datetime(2026, 11, 15, 7, tzinfo=PERTH)
        for value in [None, float('nan'), float('inf'), '60']:
            decision = hw.hot_water_decision(now, {'battery_soc': value, 'solar_kw': 5, 'grid_kw': -4, 'hot_water_kw': 0}, True)
            self.assertFalse(decision[0])

    def test_daily_cutoff_must_target_right_relay_and_all_days(self):
        job = {'enable': True, 'timespec': '0 0 18 * * SUN,MON,TUE,WED,THU,FRI,SAT', 'calls': [{'method': 'switch.set', 'params': {'id': 0, 'on': False}}]}
        self.assertTrue(hw.has_daily_cutoff([job], 0))
        self.assertFalse(hw.has_daily_cutoff([job], 1))
        self.assertFalse(hw.has_daily_cutoff([{**job, 'enable': False}], 0))
        self.assertFalse(hw.has_daily_cutoff([{**job, 'timespec': '0 0 18 * * MON'}], 0))

    def test_stale_snapshot_is_rejected(self):
        now = datetime(2026, 11, 15, 7, tzinfo=PERTH)
        for delta, expected in [(30, True), (121, False), (-60, False)]:
            snapshot = {'captured_at': (now - timedelta(seconds=delta)).isoformat(), 'status': 'ok'}
            self.assertEqual(hw.fresh(snapshot, now, 120), expected)


class YardianTests(unittest.TestCase):
    def test_disabled_zone_or_excess_duration_cannot_start(self):
        with patch.object(yard, 'get_yardian_status', return_value={'available': True, 'zones': [{'id': 0, 'enabled': False}]}), patch.object(yard, 'request_yardian') as request:
            for minutes in [0, 61, 5]:
                with self.assertRaises(yard.YardianUnavailable):
                    yard.run_yardian_command('start', 0, minutes)
            request.assert_not_called()

    def test_bounded_duration_sent_in_seconds_and_stop_is_always_available(self):
        status = {'available': True, 'zones': [{'id': 2, 'enabled': True}], 'standby': False, 'rain_delay': 0, 'freeze_prevent': False}
        with patch.object(yard, 'get_yardian_status', return_value=status), patch.object(yard, 'request_yardian', return_value={}) as request:
            yard.run_yardian_command('start', 2, 5)
            payload = request.call_args.args[1]
            self.assertEqual(json.loads(payload['sPayload']), [[-1, 0, 0, 2, 300]])
            yard.run_yardian_command('stop')
            self.assertEqual(request.call_args.args[1]['sEvent'], 'AE_IRR_STOP_INST_TASK')


if __name__ == '__main__':
    unittest.main()
