"""Buttons to act on the lights now."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GoveeSchedulerConfigEntry
from .coordinator import LightScheduler
from .entity import SchedulerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoveeSchedulerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    scheduler = entry.runtime_data

    async def refresh(s: LightScheduler) -> None:
        await s.async_refresh_snapshots()
        await s.async_replan()

    async_add_entities(
        [
            ActionButton(scheduler, entry, "apply_now", lambda s: s.async_apply()),
            ActionButton(scheduler, entry, "lights_off", lambda s: s.async_turn_off()),
            ActionButton(
                scheduler, entry, "refresh", refresh, category=EntityCategory.CONFIG
            ),
        ]
    )


class ActionButton(SchedulerEntity, ButtonEntity):
    def __init__(
        self,
        scheduler: LightScheduler,
        entry,
        key: str,
        action: Callable[[LightScheduler], Awaitable[None]],
        category: EntityCategory | None = None,
    ) -> None:
        super().__init__(scheduler, entry, key)
        self._action = action
        self._attr_entity_category = category

    async def async_press(self) -> None:
        await self._action(self.scheduler)
