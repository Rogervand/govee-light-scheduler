"""Shared base for this integration's entities."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import CONF_DEVICE, CONF_DEVICE_NAME, CONF_SKU, DOMAIN
from .coordinator import LightScheduler


class SchedulerEntity(Entity):
    """An entity that updates whenever the scheduler changes."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, scheduler: LightScheduler, entry: ConfigEntry, key: str) -> None:
        self.scheduler = scheduler
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.data[CONF_DEVICE]}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.data[CONF_DEVICE])},
            name=entry.data.get(CONF_DEVICE_NAME) or entry.title,
            manufacturer="Govee",
            model=entry.data[CONF_SKU],
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.scheduler.async_add_listener(self.async_write_ha_state))
