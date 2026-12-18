"""Tests for reported zone and source media-player attributes."""

from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from aiorussound import UnsupportedFeatureError
from aiorussound.rio.alarm import AlarmSchedule, AlarmSnapshot, AlarmState
from aiorussound.rio.models import PlayStatus
from aiorussound.util import map_rio_to_dict
from homeassistant.components.russound_rio.media_player import RussoundZoneDevice


class SourceAttributesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = {}
        self.zone = SimpleNamespace(current_source=4)
        self.entity = SimpleNamespace(
            _client=SimpleNamespace(state=self.state),
            _controller=SimpleNamespace(controller_id=2),
            _zone_id=6,
            _zone=self.zone,
            _alarm_snapshot=None,
        )

    def attributes(self) -> dict:
        return RussoundZoneDevice.extra_state_attributes.fget(self.entity)

    def test_unreported_values_are_unknown(self) -> None:
        self.assertEqual(
            self.attributes(),
            dict.fromkeys(
                (
                    "shared_source",
                    "source_id",
                    "source_type",
                    "source_mode",
                    "channel_name",
                    "radio_text",
                )
            ),
        )

    def test_zone_source_changes_follow_reported_controller_values(self) -> None:
        map_rio_to_dict(self.state, "C[2].Z[6]", "currentSource", "4")
        map_rio_to_dict(self.state, "C[2].Z[6]", "sharedSource", "ON")
        map_rio_to_dict(self.state, "S[4]", "type", "Russound Media Streamer")
        map_rio_to_dict(self.state, "S[4]", "mode", "SiriusXM")
        map_rio_to_dict(self.state, "S[4]", "channelName", "Example station")
        map_rio_to_dict(self.state, "S[4]", "radioText", "Example text")
        self.assertEqual(
            self.attributes(),
            {
                "source_id": 4,
                "shared_source": True,
                "source_type": "Russound Media Streamer",
                "source_mode": "SiriusXM",
                "channel_name": "Example station",
                "radio_text": "Example text",
            },
        )
        map_rio_to_dict(self.state, "S[5]", "mode", "Spotify")
        map_rio_to_dict(self.state, "C[2].Z[6]", "currentSource", "5")
        map_rio_to_dict(self.state, "C[2].Z[6]", "sharedSource", "OFF")
        self.zone.current_source = 5
        self.assertEqual(
            self.attributes(),
            {
                "source_id": 5,
                "shared_source": False,
                "source_type": None,
                "source_mode": "Spotify",
                "channel_name": None,
                "radio_text": None,
            },
        )
        map_rio_to_dict(self.state, "C[2].Z[6]", "sharedSource", "UNKNOWN")
        self.assertIsNone(self.attributes()["shared_source"])


class AlarmMediaTests(unittest.TestCase):
    """Exercise alarm-only notifications independently of zone power."""

    def setUp(self) -> None:
        self.player = object.__new__(RussoundZoneDevice)
        self.player._zone_id = 4
        self.source = SimpleNamespace(play_status=PlayStatus.PLAYING)
        zone = SimpleNamespace(
            current_source=5, status=False, fetch_current_source=lambda: self.source
        )
        self.player._controller = SimpleNamespace(controller_id=2, zones={4: zone})
        self.stream = {
            "name": "Streamer #3",
            "mode": "SiriusXM",
            "playStatus": "playing",
            "songName": "Where You Are",
            "artistName": "Christopher Jackson/Various",
            "channelName": "302  Disney Hits",
        }
        self.player._client = SimpleNamespace(
            state={
                "C": {2: {"Z": {4: {"currentSource": "5", "sharedSource": "ON"}}}},
                "S": {5: self.stream, 1: {"name": "Tuner"}},
            }
        )
        self.player.async_write_ha_state = Mock()
        self.player._alarm_snapshot = None

    def update(self, state: AlarmState, kind: str = "FAVORITE") -> None:
        alarm = AlarmSchedule(
            "C[2].Z[4]", 2, "Alarm", True, state, 579, False, ("friday",), kind, 1, 15
        )
        self.player._alarm_update(AlarmSnapshot(alarm.zone, "1.0", (alarm,), ""), ())

    def test_ringing_off_zone_preserves_power_and_tracks_source(self) -> None:
        self.assertNotIn("ringing_selected_source", self.player.extra_state_attributes)
        self.update(AlarmState.ON)
        self.player.async_write_ha_state.assert_called_once()
        self.assertEqual(self.player.state, "off")
        attrs = self.player.extra_state_attributes
        self.assertEqual(attrs["ringing_alarms"][0]["configured_source_id"], 1)
        selected = attrs["ringing_selected_source"]
        self.assertEqual(selected["source_id"], 5)
        self.assertTrue(selected["shared_source"])
        self.assertEqual(selected["title"], "Where You Are")
        self.stream["songName"] = "Next track"
        self.assertEqual(
            self.player.extra_state_attributes["ringing_selected_source"]["title"],
            "Next track",
        )
        self.stream["playStatus"] = "stopped"
        self.assertNotIn(
            "title", self.player.extra_state_attributes["ringing_selected_source"]
        )
        self.update(AlarmState.SNOOZE)
        self.assertNotIn("ringing_selected_source", self.player.extra_state_attributes)
        self.update(AlarmState.ON)
        self.update(AlarmState.OFF)
        self.assertNotIn("ringing_alarms", self.player.extra_state_attributes)
        self.assertNotIn("ringing_selected_source", self.player.extra_state_attributes)

    def test_chime_and_disconnect_do_not_claim_streamer_playback(self) -> None:
        self.update(AlarmState.ON, "CHIME")
        self.assertNotIn("ringing_selected_source", self.player.extra_state_attributes)
        self.update(AlarmState.ON)
        self.player._alarm_update(None, ())
        self.assertNotIn("ringing_alarms", self.player.extra_state_attributes)
        self.assertNotIn("ringing_selected_source", self.player.extra_state_attributes)

    def test_other_zone_on_same_streamer_has_no_alarm_metadata(self) -> None:
        other = object.__new__(RussoundZoneDevice)
        other._client = self.player._client
        other._zone_id = 1
        other._controller = SimpleNamespace(
            controller_id=3,
            zones={
                1: SimpleNamespace(
                    current_source=5,
                    status=False,
                    fetch_current_source=lambda: self.source,
                )
            },
        )
        other._client.state["C"][3] = {"Z": {1: {"currentSource": "5"}}}
        other._alarm_snapshot = None
        self.update(AlarmState.ON)
        self.assertEqual(other.state, "off")
        self.assertEqual(other.extra_state_attributes["source_id"], 5)
        self.assertNotIn("ringing_selected_source", other.extra_state_attributes)
        self.assertNotIn("ringing_alarms", other.extra_state_attributes)


class AlarmWatchTests(unittest.IsolatedAsyncioTestCase):
    """Verify media player subscription lifecycle and capability gating."""

    def setUp(self) -> None:
        self.player = object.__new__(RussoundZoneDevice)
        self.player._zone_id = 4
        self.player._controller = SimpleNamespace(
            controller_id=2, zones={4: SimpleNamespace(device_str="C[2].Z[4]")}
        )
        self.player._client = SimpleNamespace(
            register_state_update_callbacks=AsyncMock(), watch_zone_alarms=AsyncMock()
        )
        self.player.async_on_remove = Mock()

    async def test_registers_zone_observer_and_cleanup(self) -> None:
        unsubscribe = Mock()
        self.player._client.watch_zone_alarms.return_value = unsubscribe
        await self.player.async_added_to_hass()
        self.player._client.watch_zone_alarms.assert_awaited_once_with(
            "C[2].Z[4]", self.player._alarm_update
        )
        self.player.async_on_remove.assert_called_once_with(unsubscribe)

    async def test_unsupported_alarm_keeps_ordinary_zone_updates(self) -> None:
        self.player._client.watch_zone_alarms.side_effect = UnsupportedFeatureError()
        await self.player.async_added_to_hass()
        self.player._client.register_state_update_callbacks.assert_awaited_once()
        self.player.async_on_remove.assert_not_called()


if __name__ == "__main__":
    unittest.main()
