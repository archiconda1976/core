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
ATTR_ALARM_ID = "alarm_id"
_LOGGER = logging.getLogger(__name__)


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


def async_register_alarm_services(hass: HomeAssistant) -> None:
    """Register actions once; resolve the entity at call time across entries."""

    async def handle(call: ServiceCall) -> None:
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
            else:
                await entity._zone.dismiss_alarm(call.data[ATTR_ALARM_ID])
        except (RussoundError, TimeoutError) as err:
            raise HomeAssistantError(f"Russound alarm action failed: {err}") from err

    for service in (SERVICE_SNOOZE, SERVICE_DISMISS):
        if not hass.services.has_service(MEDIA_PLAYER_DOMAIN, service):
            hass.services.async_register(
                MEDIA_PLAYER_DOMAIN, service, handle, schema=ALARM_SERVICE_SCHEMA
            )
            _LOGGER.debug("Registered %s.%s", MEDIA_PLAYER_DOMAIN, service)
