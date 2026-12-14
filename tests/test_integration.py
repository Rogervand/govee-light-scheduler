"""Tests that run the integration inside a real Home Assistant test instance."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.govee_light_scheduler.api import GoveeApiError, GoveeAuthError
from custom_components.govee_light_scheduler.const import DOMAIN

TZ = ZoneInfo("America/Detroit")
SKU, DEVICE = "H705D", "0C:67:C7:53:76:84:67:5E"
SNAPSHOTS = {"Warm White": 4368398, "Spooky": 4363421, "Lions Blue": 4363416, "Xmas": 4368428}

DEVICES = [
    {
        "sku": SKU,
        "device": DEVICE,
        "deviceName": "Eave Lights",
        "capabilities": [
            {"type": "devices.capabilities.on_off", "instance": "powerSwitch"},
            {
                "type": "devices.capabilities.dynamic_scene",
                "instance": "snapshot",
                "parameters": {
                    "dataType": "ENUM",
                    "options": [{"name": n, "value": v} for n, v in SNAPSHOTS.items()],
                },
            },
        ],
    },
    {"sku": "H6008", "device": "AA:BB", "deviceName": "Bulb", "capabilities": []},
]

RULES = [
    {"id": "h", "match": "Halloween", "snapshot": "Spooky", "days_before": 13, "days_after": 0,
     "priority": 50, "on_time": None, "off_time": None},
    {"id": "l", "match": "Lions", "snapshot": "Lions Blue", "days_before": 0, "days_after": 0,
     "priority": 50, "on_time": "19:00", "off_time": "01:00"},
]

CALENDAR_EVENTS = [
    {"summary": "Halloween", "start": "2026-10-31", "end": "2026-11-01"},
    {"summary": "Lions vs Packers", "start": "2026-10-25T16:25:00-04:00", "end": "2026-10-25T19:30:00-04:00"},
]


@pytest.fixture
async def setup_hass(hass: HomeAssistant):
    await hass.config.async_set_time_zone("America/Detroit")
    hass.config.latitude, hass.config.longitude = 42.96, -85.67  # Grand Rapids
    calls: list[dict[str, Any]] = []

    async def get_events(call: ServiceCall):
        calls.append(dict(call.data))
        start = datetime.fromisoformat(str(call.data["start_date_time"]))
        end = datetime.fromisoformat(str(call.data["end_date_time"]))
        out = []
        for e in CALENDAR_EVENTS:
            s = datetime.fromisoformat(e["start"] if "T" in e["start"] else e["start"] + "T00:00:00-04:00")
            f = datetime.fromisoformat(e["end"] if "T" in e["end"] else e["end"] + "T00:00:00-04:00")
            if s < end and f > start:
                out.append(e)
        ids = call.data.get("entity_id", ["calendar.light_control"])
        if isinstance(ids, str):
            ids = [ids]
        return {eid: {"events": out} for eid in ids}

    hass.services.async_register(
        "calendar", "get_events", get_events, supports_response=SupportsResponse.ONLY
    )
    hass.states.async_set("calendar.light_control", "off")
    return calls


@pytest.fixture
def govee():
    with (
        patch(
            "custom_components.govee_light_scheduler.api.GoveeClient.get_devices",
            AsyncMock(return_value=DEVICES),
        ) as get_devices,
        patch(
            "custom_components.govee_light_scheduler.api.GoveeClient.set_power", AsyncMock()
        ) as set_power,
        patch(
            "custom_components.govee_light_scheduler.api.GoveeClient.set_snapshot", AsyncMock()
        ) as set_snapshot,
        patch("custom_components.govee_light_scheduler.coordinator.POWER_ON_SETTLE_SECONDS", 0),
    ):
        yield {"get_devices": get_devices, "set_power": set_power, "set_snapshot": set_snapshot}


def make_entry(rules=RULES) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Eave Lights",
        unique_id=DEVICE,
        data={"api_key": "k", "sku": SKU, "device": DEVICE, "device_name": "Eave Lights"},
        options={
            "calendar_entity": "calendar.light_control",
            "default_snapshot": "Warm White",
            "default_on_time": "sunset",
            "default_off_time": "23:00",
            "rules": rules,
        },
    )


# ----- setup screens -------------------------------------------------


async def test_config_flow_creates_entry(hass, setup_hass, govee):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "secret"})
    assert result["step_id"] == "device"
    # only the device with snapshots is offered
    options = result["data_schema"].schema["device"].config["options"]
    assert [o["value"] for o in options] == [DEVICE]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device": DEVICE})
    assert result["step_id"] == "defaults"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"calendar_entity": "calendar.light_control", "default_snapshot": "Warm White",
         "default_on_time": "sunset-10", "default_off_time": "nope"},
    )
    assert result["errors"] == {"default_off_time": "invalid_time"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"calendar_entity": "calendar.light_control", "default_snapshot": "Warm White",
         "default_on_time": "sunset-10", "default_off_time": "23:30"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Eave Lights"
    assert result["data"]["sku"] == SKU
    assert result["options"]["rules"] == []
    assert result["options"]["default_on_time"] == "sunset-10"


@pytest.mark.parametrize(("exc", "error"), [(GoveeAuthError("x"), "invalid_auth"), (GoveeApiError("x"), "cannot_connect")])
async def test_config_flow_errors(hass, setup_hass, govee, exc, error):
    govee["get_devices"].side_effect = exc
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "bad"})
    assert result["errors"] == {"base": error}


async def test_options_add_edit_delete_rule(hass, setup_hass, govee, freezer):
    freezer.move_to(datetime(2026, 10, 20, 10, 0, tzinfo=TZ))
    entry = make_entry(rules=[])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # add
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["defaults", "add_rule"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "add_rule"})
    snap_opts = result["data_schema"].schema["snapshot"].config["options"]
    assert snap_opts == sorted(SNAPSHOTS, key=str.casefold)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"match": " Halloween ", "snapshot": "Spooky", "days_before": 13.0, "days_after": 0,
         "priority": 40.0, "on_time": "sunset-15", "off_time": "bad"},
    )
    assert result["errors"] == {"off_time": "invalid_time"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"match": " Halloween ", "snapshot": "Spooky", "days_before": 13.0, "days_after": 0,
         "priority": 40.0, "on_time": "sunset-15"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    (rule,) = entry.options["rules"]
    assert rule["match"] == "Halloween" and rule["days_before"] == 13 and rule["priority"] == 40
    assert rule["on_time"] == "sunset-15" and rule["off_time"] is None
    # the new rule is live after the reload
    assert hass.states.get("sensor.eave_lights_tonight_s_snapshot").state == "Spooky"

    # edit
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "edit_rule" in result["menu_options"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "edit_rule"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"id": rule["id"]})
    assert result["step_id"] == "edit_rule_form"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"match": "Halloween", "snapshot": "Xmas", "days_before": 2, "days_after": 1, "priority": 40},
    )
    await hass.async_block_till_done()
    (edited,) = entry.options["rules"]
    assert edited["id"] == rule["id"] and edited["snapshot"] == "Xmas" and edited["on_time"] is None

    # delete
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "delete_rule"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"rules": [rule["id"]]})
    await hass.async_block_till_done()
    assert entry.options["rules"] == []


# ----- the schedule --------------------------------------------------


async def test_plan_sensors_and_nightly_cycle(hass, setup_hass, govee, freezer):
    freezer.move_to(datetime(2026, 10, 20, 10, 0, tzinfo=TZ))
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.eave_lights_tonight_s_event").state == "Halloween"
    assert hass.states.get("sensor.eave_lights_tonight_s_snapshot").state == "Spooky"
    on_at = datetime.fromisoformat(hass.states.get("sensor.eave_lights_lights_on").state)
    off_at = datetime.fromisoformat(hass.states.get("sensor.eave_lights_lights_off").state)
    assert on_at.astimezone(TZ).date().isoformat() == "2026-10-20" and 18 <= on_at.astimezone(TZ).hour <= 19
    assert off_at.astimezone(TZ) == datetime(2026, 10, 20, 23, 0, tzinfo=TZ)
    govee["set_power"].assert_not_called()

    # sunset: lights on with the Halloween snapshot
    # (the sensor shows whole seconds; the real sunset has microseconds)
    on_at += timedelta(seconds=1)
    freezer.move_to(on_at)
    async_fire_time_changed(hass, on_at)
    await hass.async_block_till_done()
    govee["set_power"].assert_awaited_with(SKU, DEVICE, True)
    govee["set_snapshot"].assert_awaited_once_with(SKU, DEVICE, SNAPSHOTS["Spooky"])

    # 23:00: off
    freezer.move_to(off_at)
    async_fire_time_changed(hass, off_at)
    await hass.async_block_till_done()
    govee["set_power"].assert_awaited_with(SKU, DEVICE, False)


async def test_game_beats_holiday_and_off_after_midnight(hass, setup_hass, govee, freezer):
    freezer.move_to(datetime(2026, 10, 25, 12, 30, tzinfo=TZ))
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.eave_lights_tonight_s_snapshot").state == "Lions Blue"
    on_at = datetime(2026, 10, 25, 19, 0, tzinfo=TZ)
    off_at = datetime(2026, 10, 26, 1, 0, tzinfo=TZ)
    assert datetime.fromisoformat(hass.states.get("sensor.eave_lights_lights_on").state) == on_at
    assert datetime.fromisoformat(hass.states.get("sensor.eave_lights_lights_off").state) == off_at

    freezer.move_to(on_at)
    async_fire_time_changed(hass, on_at)
    await hass.async_block_till_done()
    govee["set_snapshot"].assert_awaited_once_with(SKU, DEVICE, SNAPSHOTS["Lions Blue"])

    # midnight passes; the noon replan of the new day hasn't run, off still pending
    freezer.move_to(off_at)
    async_fire_time_changed(hass, off_at)
    await hass.async_block_till_done()
    govee["set_power"].assert_awaited_with(SKU, DEVICE, False)


async def test_restart_after_midnight_keeps_last_nights_off(hass, setup_hass, govee, freezer):
    freezer.move_to(datetime(2026, 10, 26, 0, 30, tzinfo=TZ))
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # still showing last night's game until its 01:00 off time
    assert hass.states.get("sensor.eave_lights_tonight_s_event").state == "Lions vs Packers"
    off_at = datetime(2026, 10, 26, 1, 0, tzinfo=TZ)
    freezer.move_to(off_at)
    async_fire_time_changed(hass, off_at)
    await hass.async_block_till_done()
    govee["set_power"].assert_awaited_with(SKU, DEVICE, False)


async def test_schedule_switch_and_buttons(hass, setup_hass, govee, freezer):
    freezer.move_to(datetime(2026, 11, 5, 10, 0, tzinfo=TZ))
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.eave_lights_tonight_s_event").state == "Default"

    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.eave_lights_automatic_schedule"}, blocking=True)
    on_at = datetime.fromisoformat(hass.states.get("sensor.eave_lights_lights_on").state) + timedelta(seconds=1)
    freezer.move_to(on_at)
    async_fire_time_changed(hass, on_at)
    await hass.async_block_till_done()
    govee["set_power"].assert_not_called()

    # buttons still work with the schedule off
    await hass.services.async_call("button", "press", {"entity_id": "button.eave_lights_apply_tonight_s_snapshot"}, blocking=True)
    govee["set_snapshot"].assert_awaited_once_with(SKU, DEVICE, SNAPSHOTS["Warm White"])
    await hass.services.async_call("button", "press", {"entity_id": "button.eave_lights_turn_lights_off"}, blocking=True)
    govee["set_power"].assert_awaited_with(SKU, DEVICE, False)


async def test_missing_snapshot_falls_back_to_default(hass, setup_hass, govee, freezer):
    freezer.move_to(datetime(2026, 10, 20, 10, 0, tzinfo=TZ))
    rules = [dict(RULES[0], snapshot="Deleted In App")]
    entry = make_entry(rules)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call("button", "press", {"entity_id": "button.eave_lights_apply_tonight_s_snapshot"}, blocking=True)
    govee["set_snapshot"].assert_awaited_once_with(SKU, DEVICE, SNAPSHOTS["Warm White"])
    attrs = hass.states.get("sensor.eave_lights_tonight_s_event").attributes
    assert "Deleted In App" in attrs["last_error"]


async def test_calendar_missing_uses_default(hass, setup_hass, govee, freezer):
    freezer.move_to(datetime(2026, 10, 20, 10, 0, tzinfo=TZ))
    hass.services.async_remove("calendar", "get_events")
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.eave_lights_tonight_s_event")
    assert state.state == "Default"
    assert "calendar.light_control" in state.attributes["last_error"]


async def test_setup_retries_when_govee_down(hass, setup_hass, govee):
    govee["get_devices"].side_effect = GoveeApiError("down")
    entry = make_entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is config_entries.ConfigEntryState.SETUP_RETRY


async def test_rules_sensor(hass, setup_hass, govee, freezer):
    freezer.move_to(datetime(2026, 10, 20, 10, 0, tzinfo=TZ))
    rules = [*RULES, dict(RULES[0], id="x", match="Easter", snapshot="Gone", priority=5)]
    entry = make_entry(rules)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.eave_lights_rules")
    assert state.state == "3"
    listed = state.attributes["rules"]
    assert [r["match"] for r in listed] == ["Easter", "Halloween", "Lions"]  # by priority
    assert listed[0]["snapshot_in_govee"] is False
    assert listed[2]["on_time"] == "19:00" and listed[2]["off_time"] == "01:00"
    assert state.attributes["default_snapshot"] == "Warm White"
    assert state.attributes["calendar"] == "calendar.light_control"
