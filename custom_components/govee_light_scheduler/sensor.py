"""Sensors showing tonight's plan."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GoveeSchedulerConfigEntry
from .entity import SchedulerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoveeSchedulerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    scheduler = entry.runtime_data
    async_add_entities(
        [
            EventSensor(scheduler, entry, "event"),
            SnapshotSensor(scheduler, entry, "snapshot"),
            TimeSensor(scheduler, entry, "on_time", "on_at"),
            TimeSensor(scheduler, entry, "off_time", "off_at"),
            RulesSensor(scheduler, entry, "rules"),
        ]
    )


class EventSensor(SchedulerEntity, SensorEntity):
    """The calendar event driving tonight's lights, or "Default"."""

    @property
    def native_value(self) -> str | None:
        current = self.scheduler.current
        return current.plan.source if current else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        current = self.scheduler.current
        attrs: dict[str, Any] = {
            "enabled": self.scheduler.enabled,
            "last_action": self.scheduler.last_action,
            "last_error": self.scheduler.last_error,
        }
        if current:
            plan = current.plan
            attrs["night"] = plan.night.isoformat()
            attrs["rule"] = plan.rule.match if plan.rule else None
            attrs["priority"] = plan.rule.priority if plan.rule else None
            if plan.event:
                attrs["event_first_day"] = plan.event.first_day.isoformat()
                attrs["event_last_day"] = plan.event.last_day.isoformat()
        return attrs


class SnapshotSensor(SchedulerEntity, SensorEntity):
    """The snapshot tonight's lights will use."""

    @property
    def native_value(self) -> str | None:
        current = self.scheduler.current
        return current.plan.snapshot if current else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        current = self.scheduler.current
        name = current.plan.snapshot if current else None
        return {
            "snapshot_value": self.scheduler.snapshots.get(name) if name else None,
            "available_in_govee": name in self.scheduler.snapshots if name else None,
            "snapshots": sorted(self.scheduler.snapshots),
        }


class TimeSensor(SchedulerEntity, SensorEntity):
    """When tonight's lights switch on or off."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, scheduler, entry, key: str, field: str) -> None:
        super().__init__(scheduler, entry, key)
        self._field = field

    @property
    def native_value(self) -> datetime | None:
        current = self.scheduler.current
        return getattr(current, self._field) if current else None


class RulesSensor(SchedulerEntity, SensorEntity):
    """Number of event rules; the full list and the defaults are in the attributes."""

    _attr_native_unit_of_measurement = "rules"

    @property
    def native_value(self) -> int:
        return len(self.scheduler.rules)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rules = sorted(self.scheduler.rules, key=lambda r: (r.priority, r.match.casefold()))
        return {
            "rules": [
                {
                    "match": r.match,
                    "snapshot": r.snapshot,
                    "days_before": r.days_before,
                    "days_after": r.days_after,
                    "priority": r.priority,
                    "on_time": r.on_time,
                    "off_time": r.off_time,
                    "snapshot_in_govee": r.snapshot in self.scheduler.snapshots
                    if self.scheduler.snapshots
                    else None,
                }
                for r in rules
            ],
            "calendar": self.scheduler.calendar_entity,
            "default_snapshot": self.scheduler.default_snapshot,
            "default_on_time": self.scheduler.default_on,
            "default_off_time": self.scheduler.default_off,
        }
