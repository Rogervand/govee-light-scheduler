"""Govee Light Scheduler: calendar-driven snapshots for Govee lights."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.start import async_at_started

from .api import GoveeApiError, GoveeAuthError, GoveeClient
from .const import CONF_API_KEY, CONF_DEVICE, CONF_SKU
from .coordinator import LightScheduler

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]

type GoveeSchedulerConfigEntry = ConfigEntry[LightScheduler]


async def async_setup_entry(hass: HomeAssistant, entry: GoveeSchedulerConfigEntry) -> bool:
    """Set up one scheduled Govee device."""
    client = GoveeClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    try:
        await client.get_snapshots(entry.data[CONF_SKU], entry.data[CONF_DEVICE])
    except GoveeAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except GoveeApiError as err:
        raise ConfigEntryNotReady(str(err)) from err

    scheduler = LightScheduler(hass, entry, client)
    entry.runtime_data = scheduler
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Wait for Home Assistant to finish starting so the calendar entity exists.
    async def _start(_hass: HomeAssistant) -> None:
        await scheduler.async_start()

    entry.async_on_unload(async_at_started(hass, _start))
    entry.async_on_unload(scheduler.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: GoveeSchedulerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GoveeSchedulerConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
