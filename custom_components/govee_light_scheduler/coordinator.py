"""Runs the nightly schedule for one Govee device."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_point_in_time,
    async_track_time_change,
)
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt as dt_util

from .api import GoveeApiError, GoveeClient
from .const import (
    CONF_DEVICE,
    CONF_SKU,
    DAILY_PLAN_HOUR,
    DEFAULT_CALENDAR,
    DEFAULT_OFF_TIME,
    DEFAULT_ON_TIME,
    OPT_CALENDAR,
    OPT_DEFAULT_OFF,
    OPT_DEFAULT_ON,
    OPT_DEFAULT_SNAPSHOT,
    OPT_RULES,
    POWER_ON_SETTLE_SECONDS,
)
from .scheduler import (
    CalEvent,
    NightPlan,
    Rule,
    TimeSpec,
    lookup_range,
    parse_event,
    parse_time_spec,
    plan_night,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScheduledNight:
    """A night's plan with its on/off times resolved to real moments."""

    plan: NightPlan
    on_at: datetime
    off_at: datetime


class LightScheduler:
    """Works out each night's plan and switches the lights at the right times."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: GoveeClient) -> None:
        self.hass = hass
        self.entry = entry
        self.client = client
        self.sku: str = entry.data[CONF_SKU]
        self.device: str = entry.data[CONF_DEVICE]

        self.snapshots: dict[str, int] = {}
        self.current: ScheduledNight | None = None
        self.enabled = True
        self.last_action: str | None = None
        self.last_error: str | None = None

        self._timers: dict[str, CALLBACK_TYPE] = {}
        self._unsub_daily: CALLBACK_TYPE | None = None
        self._listeners: list[Callable[[], None]] = []
        self._lock = asyncio.Lock()

    # ----- options -----------------------------------------------------

    @property
    def rules(self) -> list[Rule]:
        return [Rule.from_dict(r) for r in self.entry.options.get(OPT_RULES, [])]

    @property
    def calendar_entity(self) -> str:
        return self.entry.options.get(OPT_CALENDAR, DEFAULT_CALENDAR)

    @property
    def default_snapshot(self) -> str:
        return self.entry.options.get(OPT_DEFAULT_SNAPSHOT, "")

    @property
    def default_on(self) -> str:
        return self.entry.options.get(OPT_DEFAULT_ON, DEFAULT_ON_TIME)

    @property
    def default_off(self) -> str:
        return self.entry.options.get(OPT_DEFAULT_OFF, DEFAULT_OFF_TIME)

    # ----- listeners (entities) ----------------------------------------

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(update)

        @callback
        def remove() -> None:
            self._listeners.remove(update)

        return remove

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    # ----- lifecycle ---------------------------------------------------

    async def async_start(self) -> None:
        """Load snapshots, plan the current night and set the daily planning timer."""
        await self.async_refresh_snapshots()
        await self.async_replan()
        self._unsub_daily = async_track_time_change(
            self.hass, self._daily_replan, hour=DAILY_PLAN_HOUR, minute=0, second=0
        )

    @callback
    def async_stop(self) -> None:
        if self._unsub_daily:
            self._unsub_daily()
            self._unsub_daily = None
        self._cancel_timers()

    async def _daily_replan(self, _now: datetime) -> None:
        await self.async_replan()

    # ----- snapshots ---------------------------------------------------

    async def async_refresh_snapshots(self) -> dict[str, int]:
        """Re-read the device's snapshot list from Govee."""
        try:
            self.snapshots = await self.client.get_snapshots(self.sku, self.device)
        except GoveeApiError as err:
            self._error(f"Could not read snapshots: {err}")
        else:
            _LOGGER.debug("Loaded %d snapshots: %s", len(self.snapshots), list(self.snapshots))
        self._notify()
        return self.snapshots

    # ----- planning ----------------------------------------------------

    def _resolve(self, spec_text: str, day: date, fallback: str) -> datetime:
        spec = parse_time_spec(spec_text) or parse_time_spec(fallback)
        if spec is None:  # both invalid; should not happen with validated options
            spec = TimeSpec(sun_event="sunset")
        return self._resolve_spec(spec, day)

    def _resolve_spec(self, spec: TimeSpec, day: date) -> datetime:
        if spec.clock is not None:
            return dt_util.as_local(
                datetime.combine(day, spec.clock, tzinfo=dt_util.get_default_time_zone())
            )
        moment = get_astral_event_date(self.hass, spec.sun_event, day)
        if moment is None:  # sun never sets/rises here today
            moment = datetime.combine(
                day,
                datetime.min.time().replace(hour=18 if spec.sun_event == "sunset" else 6),
                tzinfo=dt_util.get_default_time_zone(),
            )
        return dt_util.as_local(moment) + timedelta(minutes=spec.offset_minutes)

    async def _fetch_events(self, night: date, rules: list[Rule]) -> list[CalEvent]:
        first, after_last = lookup_range(night, rules)
        start = dt_util.start_of_local_day(first)
        end = dt_util.start_of_local_day(after_last)
        try:
            response = await self.hass.services.async_call(
                "calendar",
                "get_events",
                {"start_date_time": start.isoformat(), "end_date_time": end.isoformat()},
                target={"entity_id": self.calendar_entity},
                blocking=True,
                return_response=True,
            )
        except (HomeAssistantError, ValueError) as err:
            self._error(f"Could not read {self.calendar_entity}: {err}")
            return []
        raw_events = ((response or {}).get(self.calendar_entity) or {}).get("events") or []
        tz = dt_util.get_default_time_zone()
        events = [e for e in (parse_event(r, tz) for r in raw_events) if e is not None]
        return events

    async def async_plan_for(self, night: date) -> ScheduledNight:
        """Build the plan for one night from the calendar as it is now."""
        rules = self.rules
        events = await self._fetch_events(night, rules) if rules else []
        plan = plan_night(
            night, events, rules, self.default_snapshot, self.default_on, self.default_off
        )
        on_at = self._resolve(plan.on_time, night, self.default_on)
        off_at = self._resolve(plan.off_time, night, self.default_off)
        if off_at <= on_at:  # e.g. off at 01:00 or at sunrise: the next morning
            off_at = self._resolve(plan.off_time, night + timedelta(days=1), self.default_off)
        return ScheduledNight(plan, on_at, off_at)

    async def async_replan(self) -> None:
        """Re-plan last night (in case its off time is still ahead) and tonight."""
        async with self._lock:
            now = dt_util.now()
            today = now.date()
            last_night = await self.async_plan_for(today - timedelta(days=1))
            tonight = await self.async_plan_for(today)

            self._cancel_timers()
            if last_night.off_at > now:
                self._set_timer("off_last", last_night.off_at, self._fire_off)
            if tonight.on_at > now:
                self._set_timer("on", tonight.on_at, self._fire_on)
            if tonight.off_at > now:
                self._set_timer("off", tonight.off_at, self._fire_off)

            self.current = last_night if last_night.off_at > now else tonight
        self._notify()

    # ----- timers ------------------------------------------------------

    @callback
    def _set_timer(
        self, key: str, when: datetime, action: Callable[[datetime], Any]
    ) -> None:
        if key in self._timers:
            self._timers.pop(key)()
        self._timers[key] = async_track_point_in_time(self.hass, action, when)

    @callback
    def _cancel_timers(self) -> None:
        for unsub in self._timers.values():
            unsub()
        self._timers.clear()

    async def _fire_on(self, _now: datetime) -> None:
        self._timers.pop("on", None)
        # Re-read the calendar so events added during the day are honored.
        tonight = await self.async_plan_for(dt_util.now().date())
        self.current = tonight
        if tonight.off_at > dt_util.now():
            self._set_timer("off", tonight.off_at, self._fire_off)
        if self.enabled:
            await self.async_apply(tonight.plan)
        self._notify()

    async def _fire_off(self, _now: datetime) -> None:
        for key in ("off", "off_last"):
            self._timers.pop(key, None)
        if self.enabled:
            await self.async_turn_off()
        self._notify()

    # ----- actions -----------------------------------------------------

    async def async_apply(self, plan: NightPlan | None = None) -> None:
        """Turn the lights on and apply the plan's snapshot (or the current plan)."""
        if plan is None:
            night = self.current.plan.night if self.current else dt_util.now().date()
            fresh = await self.async_plan_for(night)
            self.current = fresh
            plan = fresh.plan

        self.last_error = None
        name = plan.snapshot
        value = self.snapshots.get(name)
        if value is None:
            await self.async_refresh_snapshots()
            value = self.snapshots.get(name)
        if value is None and name != self.default_snapshot:
            self._error(
                f"Snapshot '{name}' (for {plan.source}) is not in Govee any more; "
                f"using the default '{self.default_snapshot}'"
            )
            name = self.default_snapshot
            value = self.snapshots.get(name)

        try:
            await self.client.set_power(self.sku, self.device, True)
            if value is None:
                self._error(f"Snapshot '{name}' is not in Govee; lights turned on only")
                return
            await asyncio.sleep(POWER_ON_SETTLE_SECONDS)
            await self.client.set_snapshot(self.sku, self.device, value)
        except GoveeApiError as err:
            self._error(f"Could not apply '{name}': {err}")
            return
        finally:
            self._notify()
        self.last_action = f"{dt_util.now().isoformat(timespec='seconds')} on: {name} ({plan.source})"
        _LOGGER.info("Applied snapshot %s for %s", name, plan.source)
        self._notify()

    async def async_turn_off(self) -> None:
        self.last_error = None
        try:
            await self.client.set_power(self.sku, self.device, False)
        except GoveeApiError as err:
            self._error(f"Could not turn the lights off: {err}")
            self._notify()
            return
        self.last_action = f"{dt_util.now().isoformat(timespec='seconds')} off"
        _LOGGER.info("Turned the lights off")
        self._notify()

    @callback
    def _error(self, message: str) -> None:
        _LOGGER.warning(message)
        self.last_error = message
