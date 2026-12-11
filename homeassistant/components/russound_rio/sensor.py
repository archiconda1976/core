"""Detailed zone alarm state for Russound RIO."""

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

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RussoundConfigEntry
from .entity import RussoundBaseEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RussoundConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up alarm status sensors for supported RIO controllers."""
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
        RussoundAlarmStatusSensor(hass, controller, entry, zone_id)
        for controller in client.controllers.values()
        for zone_id in controller.zones
    )


class RussoundAlarmStatusSensor(RussoundBaseEntity, SensorEntity):
    """Expose ringing and snoozed states separately from an enabled schedule."""

    _attr_name = "Alarm status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["idle", "ringing", "snoozed"]

    def __init__(self, hass, controller, entry, zone_id) -> None:
        super().__init__(hass, controller, entry, zone_id)
        self._attr_unique_id = (
            f"{self._primary_mac_address}-{self._zone.device_str}-alarm-status"
        )
        self._snapshot: AlarmSnapshot | None = None

    @property
    @override
    def available(self) -> bool:
        return self._snapshot is not None and self._client.is_connected()

    @property
    @override
    def native_value(self) -> str | None:
        if self._snapshot is None:
            return None
        states = {alarm.state for alarm in self._snapshot.alarms}
        if AlarmState.ON in states:
            return "ringing"
        if AlarmState.SNOOZE in states:
            return "snoozed"
        return "idle"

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
