"""Focused checks for single-zone Russound alarm actions."""

from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiorussound import RussoundError
from aiorussound.rio.alarm_options import AlarmOption, AlarmOptions
import voluptuous as vol

from homeassistant.components.russound_rio.alarm_services import (
    ALARM_SERVICE_SCHEMA,
    async_register_action_descriptions,
    async_register_alarm_services,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.core import HomeAssistant
from homeassistant.helpers.service import async_get_all_descriptions


class TestAlarmServices(unittest.IsolatedAsyncioTestCase):
    """Test routing, target validation and failure handling."""

    async def asyncSetUp(self) -> None:
        self.services = Mock()
        self.services.has_service.return_value = False
        self.hass = SimpleNamespace(services=self.services)
        async_register_alarm_services(self.hass)
        self.handlers = {
            call.args[1]: call.args[2]
            for call in self.services.async_register.call_args_list
        }
        self.zone = SimpleNamespace(
            snooze_alarm=AsyncMock(),
            dismiss_alarm=AsyncMock(),
            update_alarm=AsyncMock(),
            create_alarm=AsyncMock(),
            delete_alarm=AsyncMock(),
            get_alarms=AsyncMock(),
            get_alarm_options=AsyncMock(),
            device_str="C[2].Z[6]",
        )
        self.entity = SimpleNamespace(available=True, _zone=self.zone)
        self.platform = SimpleNamespace(
            domain="media_player", entities={"media_player.ben": self.entity}
        )

    async def test_routes_to_one_zone_and_propagates_alarm_id(self) -> None:
        data = ALARM_SERVICE_SCHEMA({"entity_id": ["media_player.ben"], "alarm_id": 1})
        with patch(
            "homeassistant.components.russound_rio.alarm_services.entity_platform.async_get_platforms",
            return_value=[self.platform],
        ):
            for service in ("russound_snooze_alarm", "russound_dismiss_alarm"):
                await self.handlers[service](
                    SimpleNamespace(service=service, data=data)
                )
        self.zone.snooze_alarm.assert_awaited_once_with(1)
        self.zone.dismiss_alarm.assert_awaited_once_with(1)

    async def test_rejects_multiple_or_invalid_targets(self) -> None:
        for data in (
            {"entity_id": ["media_player.ben", "media_player.other"], "alarm_id": 1},
            {"entity_id": "sensor.ben", "alarm_id": 1},
            {"entity_id": "media_player.ben", "alarm_id": True},
        ):
            with self.assertRaises(vol.Invalid):
                ALARM_SERVICE_SCHEMA(data)
        with patch(
            "homeassistant.components.russound_rio.alarm_services.entity_platform.async_get_platforms",
            return_value=[],
        ):
            with self.assertRaises(ServiceValidationError):
                await self.handlers["russound_snooze_alarm"](
                    SimpleNamespace(
                        service="russound_snooze_alarm",
                        data={"entity_id": "media_player.ben", "alarm_id": 1},
                    )
                )
        self.zone.snooze_alarm.assert_not_awaited()

    async def test_controller_errors_are_reported(self) -> None:
        self.zone.dismiss_alarm.side_effect = RussoundError("not ringing")
        with patch(
            "homeassistant.components.russound_rio.alarm_services.entity_platform.async_get_platforms",
            return_value=[self.platform],
        ):
            with self.assertRaisesRegex(HomeAssistantError, "not ringing"):
                await self.handlers["russound_dismiss_alarm"](
                    SimpleNamespace(
                        service="russound_dismiss_alarm",
                        data={"entity_id": "media_player.ben", "alarm_id": 1},
                    )
                )

    async def test_real_service_registry_validates_and_routes(self) -> None:
        hass = HomeAssistant("/tmp")
        async_register_alarm_services(hass)
        with patch(
            "homeassistant.components.russound_rio.alarm_services.entity_platform.async_get_platforms",
            return_value=[self.platform],
        ):
            await hass.services.async_call(
                "media_player",
                "russound_snooze_alarm",
                {"entity_id": "media_player.ben", "alarm_id": 1},
                blocking=True,
            )
            self.zone.snooze_alarm.assert_awaited_once_with(1)
            with self.assertRaises((vol.Invalid, ServiceValidationError)):
                await hass.services.async_call(
                    "media_player",
                    "russound_dismiss_alarm",
                    {
                        "entity_id": ["media_player.ben", "media_player.other"],
                        "alarm_id": 1,
                    },
                    blocking=True,
                )
            self.zone.dismiss_alarm.assert_not_awaited()

    async def test_action_descriptions_follow_media_player_registration(self) -> None:
        hass = HomeAssistant("/tmp")
        async_register_alarm_services(hass)
        await async_register_action_descriptions(hass)
        descriptions = (await async_get_all_descriptions(hass))["media_player"]
        create = descriptions["russound_create_alarm"]
        self.assertIn("time", create["fields"])
        self.assertIn("weekdays", create["fields"])
        self.assertEqual(create["fields"]["alarm_id"]["example"], 15)
        self.assertIn("entity_id", descriptions["russound_list_alarms"]["fields"])
        self.assertFalse(descriptions["russound_list_alarms"]["response"]["optional"])
        self.assertIn("alarm_id", descriptions["russound_snooze_alarm"]["fields"])

    async def test_edit_services_route_controller_local_time_and_enablement(
        self,
    ) -> None:
        hass = HomeAssistant("/tmp")
        async_register_alarm_services(hass)
        with patch(
            "homeassistant.components.russound_rio.alarm_services.entity_platform.async_get_platforms",
            return_value=[self.platform],
        ):
            await hass.services.async_call(
                "media_player",
                "russound_set_alarm_schedule",
                {
                    "entity_id": "media_player.ben",
                    "alarm_id": 1,
                    "time": "05:50:00",
                    "weekdays": ["monday", "friday"],
                },
                blocking=True,
            )
            self.zone.update_alarm.assert_awaited_once_with(
                1, minute=350, weekdays=("monday", "friday"), once=False
            )
            self.zone.update_alarm.reset_mock()
            await hass.services.async_call(
                "media_player",
                "russound_set_alarm_enabled",
                {"entity_id": "media_player.ben", "alarm_id": 1, "enabled": False},
                blocking=True,
            )
            self.zone.update_alarm.assert_awaited_once_with(1, enabled=False)

    async def test_invalid_edit_and_create_never_write(self) -> None:
        hass = HomeAssistant("/tmp")
        async_register_alarm_services(hass)
        with patch(
            "homeassistant.components.russound_rio.alarm_services.entity_platform.async_get_platforms",
            return_value=[self.platform],
        ):
            for data in (
                {"entity_id": "media_player.ben", "alarm_id": 1},
                {"entity_id": "media_player.ben", "alarm_id": 1, "time": "05:50:01"},
                {"entity_id": "media_player.ben", "alarm_id": 1, "weekdays": []},
            ):
                with self.assertRaises((vol.Invalid, ServiceValidationError)):
                    await hass.services.async_call(
                        "media_player",
                        "russound_set_alarm_schedule",
                        data,
                        blocking=True,
                    )
            with self.assertRaises((vol.Invalid, ServiceValidationError)):
                await hass.services.async_call(
                    "media_player",
                    "russound_create_alarm",
                    {"entity_id": "media_player.ben"},
                    blocking=True,
                )
            self.zone.update_alarm.assert_not_awaited()
            self.zone.create_alarm.assert_not_awaited()

    async def test_create_update_delete_service_contract(self) -> None:
        hass = HomeAssistant("/tmp")
        async_register_alarm_services(hass)
        with patch(
            "homeassistant.components.russound_rio.alarm_services.entity_platform.async_get_platforms",
            return_value=[self.platform],
        ):
            await hass.services.async_call(
                "media_player",
                "russound_create_alarm",
                {
                    "entity_id": "media_player.ben",
                    "alarm_id": 15,
                    "name": "Test",
                    "time": "12:00:00",
                    "weekdays": ["monday"],
                    "sound_type": "FAVORITE",
                    "source_id": 4,
                    "favorite_id": 1,
                },
                blocking=True,
            )
            created = self.zone.create_alarm.await_args.args[0]
            self.assertEqual(
                (created.alarm_id, created.minute, created.enabled), (15, 720, False)
            )
            await hass.services.async_call(
                "media_player",
                "russound_update_alarm",
                {
                    "entity_id": "media_player.ben",
                    "alarm_id": 15,
                    "name": "Edited",
                    "volume": 11,
                },
                blocking=True,
            )
            self.zone.update_alarm.assert_awaited_once_with(
                15, name="Edited", volume=11
            )
            await hass.services.async_call(
                "media_player",
                "russound_delete_alarm",
                {
                    "entity_id": "media_player.ben",
                    "alarm_id": 15,
                },
                blocking=True,
            )
            self.zone.delete_alarm.assert_awaited_once_with(15)

    async def test_read_actions_return_alarm_and_sound_options(self) -> None:
        hass = HomeAssistant("/tmp")
        self.zone.get_alarms.return_value = SimpleNamespace(
            zone="C[2].Z[6]",
            raw_json='{"zoneAlarms":{"version":"1.0","alarms":[{"id":1}]}}',
        )
        self.zone.get_alarm_options.return_value = AlarmOptions(
            sources=(AlarmOption(4, "Streamer", True),),
            favorites=(AlarmOption(1, "Favorite"),),
            chimes=(),
        )
        async_register_alarm_services(hass)
        with patch(
            "homeassistant.components.russound_rio.alarm_services.entity_platform.async_get_platforms",
            return_value=[self.platform],
        ):
            alarms = await hass.services.async_call(
                "media_player",
                "russound_list_alarms",
                {"entity_id": "media_player.ben"},
                blocking=True,
                return_response=True,
            )
            options = await hass.services.async_call(
                "media_player",
                "russound_alarm_options",
                {"entity_id": "media_player.ben"},
                blocking=True,
                return_response=True,
            )
        self.assertEqual(alarms, {"zone": "C[2].Z[6]", "alarms": [{"id": 1}]})
        self.assertEqual(options["sources"][0]["option_id"], 4)
        self.assertTrue(options["sources"][0]["chime_support"])


if __name__ == "__main__":
    unittest.main()
