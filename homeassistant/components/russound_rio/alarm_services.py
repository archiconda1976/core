"""Guarded actions for the currently ringing Russound zone alarm."""

from __future__ import annotations

import logging
from typing import Any

from aiorussound import RussoundError
import voluptuous as vol

from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_platform

from .const import DOMAIN

SERVICE_SNOOZE = "russound_snooze_alarm"
SERVICE_DISMISS = "russound_dismiss_alarm"
SERVICE_SCHEDULE = "russound_set_alarm_schedule"
SERVICE_ENABLED = "russound_set_alarm_enabled"
SERVICE_CREATE = "russound_create_alarm"
SERVICE_DELETE = "russound_delete_alarm"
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
CREATE_SCHEMA = vol.Schema({vol.Required(ATTR_ENTITY_ID): _single_entity})


def async_register_alarm_services(hass: HomeAssistant) -> None:
    """Register actions once; resolve the entity at call time across entries."""

    async def handle(call: ServiceCall) -> None:
        if call.service in (SERVICE_CREATE, SERVICE_DELETE):
            raise ServiceValidationError(
                "Creating and deleting alarms is not implemented; no changes were made"
            )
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
            if call.service == SERVICE_SNOOZE:
                await entity._zone.snooze_alarm(call.data[ATTR_ALARM_ID])
            elif call.service == SERVICE_DISMISS:
                await entity._zone.dismiss_alarm(call.data[ATTR_ALARM_ID])
            elif call.service == SERVICE_SCHEDULE:
                changes: dict[str, Any] = {}
                if "time" in call.data:
                    local_time = call.data["time"]
                    changes["minute"] = local_time.hour * 60 + local_time.minute
                if "weekdays" in call.data:
                    changes["weekdays"] = call.data["weekdays"]
                    changes["once"] = False
                await entity._zone.update_alarm(call.data[ATTR_ALARM_ID], **changes)
            elif call.service == SERVICE_ENABLED:
                await entity._zone.update_alarm(
                    call.data[ATTR_ALARM_ID], enabled=call.data["enabled"]
                )
        except (RussoundError, TimeoutError) as err:
            raise HomeAssistantError(f"Russound alarm action failed: {err}") from err

    for service, schema in (
        (SERVICE_SNOOZE, ALARM_SERVICE_SCHEMA),
        (SERVICE_DISMISS, ALARM_SERVICE_SCHEMA),
        (SERVICE_SCHEDULE, SCHEDULE_SCHEMA),
        (SERVICE_ENABLED, ENABLED_SCHEMA),
        (SERVICE_CREATE, CREATE_SCHEMA),
        (SERVICE_DELETE, ALARM_SERVICE_SCHEMA),
    ):
        if not hass.services.has_service(MEDIA_PLAYER_DOMAIN, service):
            hass.services.async_register(
                MEDIA_PLAYER_DOMAIN, service, handle, schema=schema
            )
            _LOGGER.debug("Registered %s.%s", MEDIA_PLAYER_DOMAIN, service)
