"""Zone alarm status for Russound RIO."""

import asyncio
import logging
from typing import override

from aiorussound import RussoundError, UnsupportedFeatureError
from aiorussound.rio.alarm import (
    AlarmSnapshot,
    AlarmState,
    AlarmTransition,
    require_zone_alarm_support,
)

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import RussoundConfigEntry
from .const import DOMAIN
from .entity import RussoundBaseEntity

_LOGGER = logging.getLogger(__name__)
EVENT_ALARM_STATE_CHANGED = "russound_rio_alarm_state_changed"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RussoundConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create zone sensors only when the RIO alarm capability is supported."""
    client = entry.runtime_data
    try:
        async with asyncio.timeout(5):
            await require_zone_alarm_support(client)
    except UnsupportedFeatureError:
        return
    except (RussoundError, TimeoutError):
        _LOGGER.warning(
            "Unable to determine alarm capability; alarm sensors will be unavailable"
        )
    async_add_entities(
        RussoundAlarmRingingSensor(hass, controller, entry, zone_id)
        for controller in client.controllers.values()
        for zone_id in controller.zones
    )


class RussoundAlarmRingingSensor(RussoundBaseEntity, BinarySensorEntity):
    """Expose confirmed ringing separately from schedule enablement."""

    _attr_name = "Alarm ringing"

    def __init__(self, hass, controller, entry, zone_id) -> None:
        super().__init__(hass, controller, entry, zone_id)
        self._attr_unique_id = (
            f"{self._primary_mac_address}-{self._zone.device_str}-alarm-ringing"
        )
        self._snapshot: AlarmSnapshot | None = None

    @property
    @override
    def available(self) -> bool:
        return self._snapshot is not None and self._client.is_connected()

    @property
    @override
    def is_on(self) -> bool | None:
        if self._snapshot is None:
            return None
        return any(alarm.state is AlarmState.ON for alarm in self._snapshot.alarms)

    @property
    @override
    def extra_state_attributes(self) -> dict:
        if self._snapshot is None:
            return {}
        active = [
            alarm.alarm_id
            for alarm in self._snapshot.alarms
            if alarm.state is AlarmState.ON
        ]
        snoozed = [
            alarm.alarm_id
            for alarm in self._snapshot.alarms
            if alarm.state is AlarmState.SNOOZE
        ]
        return {"ringing_alarm_ids": active, "snoozed_alarm_ids": snoozed}

    @override
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        try:
            async with asyncio.timeout(5):
                unsubscribe = await self._client.watch_zone_alarms(
                    self._zone.device_str, self._alarm_update
                )
            self.async_on_remove(unsubscribe)
        except (RussoundError, TimeoutError):
            _LOGGER.warning("Alarm watch unavailable for %s", self._zone.device_str)

    @callback
    def _alarm_update(
        self, snapshot: AlarmSnapshot | None, changes: tuple[AlarmTransition, ...]
    ) -> None:
        self._snapshot = snapshot
        self.async_write_ha_state()
        registry = er.async_get(self.hass)
        zone_entity_id = registry.async_get_entity_id(
            "media_player",
            DOMAIN,
            f"{self._primary_mac_address}-{self._zone.device_str}",
        )
        for change in changes:
            _LOGGER.debug(
                "Alarm observation zone=%s alarm_id=%s previous=%s current=%s reason=%s",
                self._zone.device_str,
                change.alarm_id,
                change.previous,
                change.current,
                "recovery" if change.previous is None else "transition",
            )
            self.hass.bus.async_fire(
                EVENT_ALARM_STATE_CHANGED,
                {
                    "entity_id": zone_entity_id,
                    "controller_id": self._controller.controller_id,
                    "zone_id": self._zone_id,
                    "alarm_id": change.alarm_id,
                    "previous_state": change.previous.value
                    if change.previous
                    else None,
                    "state": change.current.value,
                    "reason": "state_recovery"
                    if change.previous is None
                    else "state_change",
                    "observed_at": dt_util.utcnow().isoformat(),
                },
            )
