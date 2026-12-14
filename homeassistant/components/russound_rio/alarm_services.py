"""Guarded actions for the currently ringing Russound zone alarm."""

from __future__ import annotations

import logging
from dataclasses import asdict
import json
from pathlib import Path
from typing import Any

from aiorussound import RussoundError
from aiorussound.rio.alarm_lifecycle import NewAlarm
import voluptuous as vol

from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.service import async_set_service_schema
from homeassistant.util.yaml import load_yaml

from .const import DOMAIN

SERVICE_SNOOZE = "russound_snooze_alarm"
SERVICE_DISMISS = "russound_dismiss_alarm"
SERVICE_SCHEDULE = "russound_set_alarm_schedule"
SERVICE_UPDATE = "russound_update_alarm"
SERVICE_ENABLED = "russound_set_alarm_enabled"
SERVICE_CREATE = "russound_create_alarm"
SERVICE_DELETE = "russound_delete_alarm"
SERVICE_LIST = "russound_list_alarms"
SERVICE_OPTIONS = "russound_alarm_options"
ATTR_ALARM_ID = "alarm_id"
_LOGGER = logging.getLogger(__name__)
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _single_entity(value: Any) -> str:
    """Reject multi-target actions, including multi-item target lists."""
    if isinstance(value, list):
        if len(value) != 1:
            raise vol.Invalid("Select exactly one Russound zone")
        value = value[0]
    result = cv.strict_entity_id(value)
    if not result.startswith("media_player."):
        raise vol.Invalid("Select a Russound media player")
    return result


def _alarm_id(value: Any) -> int:
    """Accept only native alarm identifiers, never booleans or floats."""
    if type(value) is not int or not 1 <= value <= 15:
        raise vol.Invalid("alarm_id must be an integer from 1 through 15")
    return value


ALARM_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): _single_entity,
        vol.Required(ATTR_ALARM_ID): _alarm_id,
    }
)


def _weekdays(value: Any) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not value
        or any(day not in _DAYS for day in value)
        or len(set(value)) != len(value)
    ):
        raise vol.Invalid("weekdays must be a nonempty list of unique weekday names")
    return tuple(value)


def _minute_time(value: Any) -> Any:
    result = cv.time(value)
    if result.second or result.microsecond or result.tzinfo:
        raise vol.Invalid("time must be a controller-local time with minute precision")
    return result


def _schedule_present(value: dict) -> dict:
    if "time" not in value and "weekdays" not in value:
        raise vol.Invalid("Provide time or weekdays")
    return value


SCHEDULE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Required(ATTR_ENTITY_ID): _single_entity,
            vol.Required(ATTR_ALARM_ID): _alarm_id,
            vol.Optional("time"): _minute_time,
            vol.Optional("weekdays"): _weekdays,
        }
    ),
    _schedule_present,
)
ENABLED_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): _single_entity,
        vol.Required(ATTR_ALARM_ID): _alarm_id,
        vol.Required("enabled"): cv.boolean,
    }
)


def _integer_range(low: int, high: int):
    def validate(value: Any) -> int:
        if type(value) is not int or not low <= value <= high:
            raise vol.Invalid(f"Value must be an integer from {low} through {high}")
        return value

    return validate


def _alarm_name(value: Any) -> str:
    name = cv.string(value)
    if not name.strip() or "\r" in name or "\n" in name:
        raise vol.Invalid("Name must be a nonempty single-line string")
    return name


def _validate_create(value: dict) -> dict:
    if not value["name"].strip() or "\r" in value["name"] or "\n" in value["name"]:
        raise vol.Invalid("Name must be a nonempty single-line string")
    if value["sound_type"] == "FAVORITE" and (
        "source_id" not in value or "favorite_id" not in value
    ):
        raise vol.Invalid("Favorite alarms require source_id and favorite_id")
    if value["sound_type"] == "CHIME" and (
        "source_id" not in value or "chime_id" not in value
    ):
        raise vol.Invalid("Chime alarms require source_id and chime_id")
    return value


CREATE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Required(ATTR_ENTITY_ID): _single_entity,
            vol.Required(ATTR_ALARM_ID): _alarm_id,
            vol.Required("name"): _alarm_name,
            vol.Required("time"): _minute_time,
            vol.Required("weekdays"): _weekdays,
            vol.Required("sound_type"): vol.In(("CHIME", "FAVORITE")),
            vol.Optional("source_id"): _integer_range(1, 8),
            vol.Optional("favorite_id"): _integer_range(1, 32),
            vol.Optional("chime_id"): _integer_range(1, 12),
            vol.Optional("volume", default=10): _integer_range(0, 50),
            vol.Optional("ramp_volume", default=True): cv.boolean,
            vol.Optional("duration", default=3600): _integer_range(0, 86400),
            vol.Optional("snooze_minutes", default=15): _integer_range(0, 30),
            vol.Optional("shuffle", default=False): cv.boolean,
            vol.Optional("repeat", default=False): cv.boolean,
            vol.Optional("enabled", default=False): cv.boolean,
        }
    ),
    _validate_create,
)


def _update_present(value: dict) -> dict:
    if len(value) <= 2:
        raise vol.Invalid("Provide at least one alarm field to update")
    return value


UPDATE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Required(ATTR_ENTITY_ID): _single_entity,
            vol.Required(ATTR_ALARM_ID): _alarm_id,
            vol.Optional("time"): _minute_time,
            vol.Optional("weekdays"): _weekdays,
            vol.Optional("name"): _alarm_name,
            vol.Optional("sound_type"): vol.In(("CHIME", "FAVORITE")),
            vol.Optional("source_id"): _integer_range(1, 8),
            vol.Optional("favorite_id"): _integer_range(1, 32),
            vol.Optional("chime_id"): _integer_range(1, 12),
            vol.Optional("volume"): _integer_range(0, 50),
            vol.Optional("ramp_volume"): cv.boolean,
            vol.Optional("duration"): _integer_range(0, 86400),
            vol.Optional("snooze_minutes"): _integer_range(0, 30),
            vol.Optional("shuffle"): cv.boolean,
            vol.Optional("repeat"): cv.boolean,
            vol.Optional("enabled"): cv.boolean,
        }
    ),
    _update_present,
)

READ_SCHEMA = vol.Schema({vol.Required(ATTR_ENTITY_ID): _single_entity})


async def async_register_action_descriptions(hass: HomeAssistant) -> None:
    """Attach Russound descriptions to actions registered under media_player."""
    path = Path(__file__).with_name("services.yaml")
    descriptions = await hass.async_add_executor_job(load_yaml, str(path))
    for name, description in descriptions.items():
        if hass.services.has_service(MEDIA_PLAYER_DOMAIN, name):
            async_set_service_schema(hass, MEDIA_PLAYER_DOMAIN, name, description)


def async_register_alarm_services(hass: HomeAssistant) -> None:
    """Register actions once; resolve the entity at call time across entries."""

    async def handle(call: ServiceCall) -> dict[str, Any] | None:
        entity_id = call.data[ATTR_ENTITY_ID]
        candidates = [
            platform.entities[entity_id]
            for platform in entity_platform.async_get_platforms(hass, DOMAIN)
            if platform.domain == MEDIA_PLAYER_DOMAIN and entity_id in platform.entities
        ]
        if len(candidates) != 1:
            raise ServiceValidationError(
                "Select one available Russound zone media player"
            )
        entity = candidates[0]
        if not entity.available:
            raise ServiceValidationError("The selected Russound zone is unavailable")
        try:
            if call.service == SERVICE_LIST:
                snapshot = await entity._zone.get_alarms()
                return {
                    "zone": snapshot.zone,
                    "alarms": json.loads(snapshot.raw_json)["zoneAlarms"]["alarms"],
                }
            if call.service == SERVICE_OPTIONS:
                options = await entity._zone.get_alarm_options()
                return {"zone": entity._zone.device_str, **asdict(options)}
            if call.service == SERVICE_SNOOZE:
                await entity._zone.snooze_alarm(call.data[ATTR_ALARM_ID])
            elif call.service == SERVICE_DISMISS:
                await entity._zone.dismiss_alarm(call.data[ATTR_ALARM_ID])
            elif call.service in (SERVICE_SCHEDULE, SERVICE_UPDATE):
                changes: dict[str, Any] = {}
                if "time" in call.data:
                    local_time = call.data["time"]
                    changes["minute"] = local_time.hour * 60 + local_time.minute
                if "weekdays" in call.data:
                    changes["weekdays"] = call.data["weekdays"]
                    changes["once"] = False
                for key in (
                    "name",
                    "sound_type",
                    "source_id",
                    "favorite_id",
                    "chime_id",
                    "volume",
                    "ramp_volume",
                    "duration",
                    "snooze_minutes",
                    "shuffle",
                    "repeat",
                    "enabled",
                ):
                    if key in call.data:
                        changes[key] = call.data[key]
                await entity._zone.update_alarm(call.data[ATTR_ALARM_ID], **changes)
            elif call.service == SERVICE_ENABLED:
                await entity._zone.update_alarm(
                    call.data[ATTR_ALARM_ID], enabled=call.data["enabled"]
                )
            elif call.service == SERVICE_CREATE:
                local_time = call.data["time"]
                await entity._zone.create_alarm(
                    NewAlarm(
                        alarm_id=call.data[ATTR_ALARM_ID],
                        name=call.data["name"],
                        minute=local_time.hour * 60 + local_time.minute,
                        weekdays=call.data["weekdays"],
                        sound_type=call.data["sound_type"],
                        source_id=call.data.get("source_id", 1),
                        favorite_id=call.data.get("favorite_id", 1),
                        chime_id=call.data.get("chime_id", 1),
                        volume=call.data["volume"],
                        ramp_volume=call.data["ramp_volume"],
                        duration=call.data["duration"],
                        snooze_minutes=call.data["snooze_minutes"],
                        shuffle=call.data["shuffle"],
                        repeat=call.data["repeat"],
                        enabled=call.data["enabled"],
                    )
                )
            elif call.service == SERVICE_DELETE:
                await entity._zone.delete_alarm(call.data[ATTR_ALARM_ID])
        except (RussoundError, TimeoutError) as err:
            raise HomeAssistantError(f"Russound alarm action failed: {err}") from err

    for service, schema in (
        (SERVICE_SNOOZE, ALARM_SERVICE_SCHEMA),
        (SERVICE_DISMISS, ALARM_SERVICE_SCHEMA),
        (SERVICE_SCHEDULE, SCHEDULE_SCHEMA),
        (SERVICE_UPDATE, UPDATE_SCHEMA),
        (SERVICE_ENABLED, ENABLED_SCHEMA),
        (SERVICE_CREATE, CREATE_SCHEMA),
        (SERVICE_DELETE, ALARM_SERVICE_SCHEMA),
        (SERVICE_LIST, READ_SCHEMA),
        (SERVICE_OPTIONS, READ_SCHEMA),
    ):
        if not hass.services.has_service(MEDIA_PLAYER_DOMAIN, service):
            hass.services.async_register(
                MEDIA_PLAYER_DOMAIN,
                service,
                handle,
                schema=schema,
                supports_response=SupportsResponse.ONLY
                if service in (SERVICE_LIST, SERVICE_OPTIONS)
                else SupportsResponse.NONE,
            )
            _LOGGER.debug("Registered %s.%s", MEDIA_PLAYER_DOMAIN, service)
