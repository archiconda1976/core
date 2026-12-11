"""Focused tests for alarm state and transition event mapping."""

import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiorussound import UnsupportedFeatureError
from aiorussound.rio.alarm import AlarmState, AlarmTracker

from homeassistant.components.russound_rio.binary_sensor import (
    RussoundAlarmRingingSensor,
    async_setup_entry,
)
from homeassistant.components.russound_rio.sensor import RussoundAlarmStatusSensor


def snapshot(state: str) -> str:
    """Build one native alarm status."""
    alarm = {
        "valid": True,
        "id": 1,
        "name": "Alarm 1",
        "enable": True,
        "status": state,
        "minute": 350,
        "days": {
            "once": False,
            "sunday": False,
            "monday": True,
            "tuesday": True,
            "wednesday": True,
            "thursday": True,
            "friday": True,
            "saturday": False,
        },
    }
    return json.dumps({"zoneAlarms": {"version": "1.0", "alarms": [alarm]}})


class TestAlarmSensor(unittest.TestCase):
    """Verify confirmed state, recovery events and deduplication."""

    def test_sensor_state_and_events(self) -> None:
        sensor = object.__new__(RussoundAlarmRingingSensor)
        sensor._snapshot = None
        sensor._client = SimpleNamespace(is_connected=lambda: True)
        sensor._primary_mac_address = "primary"
        sensor._zone_id = 4
        sensor._controller = SimpleNamespace(
            controller_id=2, zones={4: SimpleNamespace(device_str="C[2].Z[4]")}
        )
        sensor.hass = SimpleNamespace(bus=SimpleNamespace(async_fire=Mock()))
        sensor.async_write_ha_state = Mock()
        registry = Mock()
        registry.async_get_entity_id.return_value = "media_player.bens_room"
        tracker = AlarmTracker("C[2].Z[4]")

        self.assertFalse(sensor.available)
        with patch(
            "homeassistant.components.russound_rio.binary_sensor.er.async_get",
            return_value=registry,
        ):
            changes = tracker.update(snapshot("ON"))
            sensor._alarm_update(tracker.snapshot, changes)
            self.assertTrue(sensor.available)
            self.assertTrue(sensor.is_on)
            event = sensor.hass.bus.async_fire.call_args.args[1]
            self.assertEqual(event["reason"], "state_recovery")
            self.assertEqual(event["entity_id"], "media_player.bens_room")
            changes = tracker.update(snapshot("SNOOZE"))
            sensor._alarm_update(tracker.snapshot, changes)
            self.assertFalse(sensor.is_on)
            self.assertEqual(sensor.extra_state_attributes["snoozed_alarm_ids"], [1])
            event = sensor.hass.bus.async_fire.call_args.args[1]
            self.assertEqual(
                (event["previous_state"], event["state"]),
                (AlarmState.ON, AlarmState.SNOOZE),
            )
            tracker.invalidate()
            sensor._alarm_update(None, ())
            self.assertFalse(sensor.available)


class TestAlarmSensorSetup(unittest.IsolatedAsyncioTestCase):
    """Controllers without alarm support receive no alarm entities."""

    async def test_unsupported_controller(self) -> None:
        add_entities = Mock()
        entry = SimpleNamespace(runtime_data=SimpleNamespace())
        with patch(
            "homeassistant.components.russound_rio.binary_sensor.require_zone_alarm_support",
            new=AsyncMock(side_effect=UnsupportedFeatureError("unsupported")),
        ):
            await async_setup_entry(Mock(), entry, add_entities)
        add_entities.assert_not_called()


class TestDetailedStatus(unittest.TestCase):
    """The status sensor keeps snoozed separate from idle."""

    def test_status_values_and_availability(self) -> None:
        sensor = object.__new__(RussoundAlarmStatusSensor)
        sensor._client = SimpleNamespace(is_connected=lambda: True)
        sensor._snapshot = None
        self.assertFalse(sensor.available)
        self.assertIsNone(sensor.native_value)
        tracker = AlarmTracker("C[2].Z[4]")
        for native, expected in (
            ("OFF", "idle"),
            ("ON", "ringing"),
            ("SNOOZE", "snoozed"),
        ):
            tracker.update(snapshot(native))
            sensor._snapshot = tracker.snapshot
            self.assertTrue(sensor.available)
            self.assertEqual(sensor.native_value, expected)


if __name__ == "__main__":
    unittest.main()
