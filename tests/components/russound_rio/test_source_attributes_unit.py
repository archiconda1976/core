"""Tests for reported zone and source media-player attributes."""

from types import SimpleNamespace
import unittest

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


if __name__ == "__main__":
    unittest.main()
