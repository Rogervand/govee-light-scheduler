"""Setup and Configure screens."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    GoveeApiError,
    GoveeAuthError,
    GoveeClient,
    has_snapshots,
    snapshots_from_device,
)
from .const import (
    CONF_API_KEY,
    CONF_DEVICE,
    CONF_DEVICE_NAME,
    CONF_SKU,
    DEFAULT_CALENDAR,
    DEFAULT_OFF_TIME,
    DEFAULT_ON_TIME,
    DEFAULT_PRIORITY,
    DOMAIN,
    MAX_DAYS,
    OPT_CALENDAR,
    OPT_DEFAULT_OFF,
    OPT_DEFAULT_ON,
    OPT_DEFAULT_SNAPSHOT,
    OPT_RULES,
    RULE_DAYS_AFTER,
    RULE_DAYS_BEFORE,
    RULE_ID,
    RULE_MATCH,
    RULE_OFF_TIME,
    RULE_ON_TIME,
    RULE_PRIORITY,
    RULE_SNAPSHOT,
)
from .scheduler import is_valid_time_spec

TIME_TEXT = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))


def _snapshot_selector(names: list[str], current: str | None = None) -> SelectSelector:
    options = sorted(set(names) | ({current} if current else set()), key=str.casefold)
    return SelectSelector(
        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN, sort=False)
    )


def _days_selector() -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(min=0, max=MAX_DAYS, step=1, mode=NumberSelectorMode.BOX)
    )


def _defaults_schema(snapshots: list[str], current: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                OPT_CALENDAR,
                **({"default": current[OPT_CALENDAR]} if current.get(OPT_CALENDAR) else {}),
            ): EntitySelector(EntitySelectorConfig(domain="calendar")),
            vol.Required(
                OPT_DEFAULT_SNAPSHOT,
                **({"default": current[OPT_DEFAULT_SNAPSHOT]} if current.get(OPT_DEFAULT_SNAPSHOT) else {}),
            ): _snapshot_selector(snapshots, current.get(OPT_DEFAULT_SNAPSHOT)),
            vol.Required(
                OPT_DEFAULT_ON, default=current.get(OPT_DEFAULT_ON, DEFAULT_ON_TIME)
            ): TIME_TEXT,
            vol.Required(
                OPT_DEFAULT_OFF, default=current.get(OPT_DEFAULT_OFF, DEFAULT_OFF_TIME)
            ): TIME_TEXT,
        }
    )


def _check_defaults(user_input: dict[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    for key in (OPT_DEFAULT_ON, OPT_DEFAULT_OFF):
        if not is_valid_time_spec(user_input.get(key)):
            errors[key] = "invalid_time"
    return errors


class GoveeSchedulerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a Govee device to schedule."""

    VERSION = 1

    def __init__(self) -> None:
        self._api_key: str = ""
        self._devices: dict[str, dict[str, Any]] = {}
        self._device: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            client = GoveeClient(async_get_clientsession(self.hass), user_input[CONF_API_KEY])
            try:
                devices = await client.get_devices()
            except GoveeAuthError:
                errors["base"] = "invalid_auth"
            except GoveeApiError:
                errors["base"] = "cannot_connect"
            else:
                self._api_key = user_input[CONF_API_KEY]
                self._devices = {d["device"]: d for d in devices if has_snapshots(d)}
                if not self._devices:
                    return self.async_abort(reason="no_devices")
                return await self.async_step_device()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_API_KEY): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._device = self._devices[user_input[CONF_DEVICE]]
            await self.async_set_unique_id(self._device["device"])
            self._abort_if_unique_id_configured()
            return await self.async_step_defaults()

        options = [
            SelectOptionDict(
                value=dev_id,
                label=f"{dev.get('deviceName') or dev_id} ({dev.get('sku')})",
            )
            for dev_id, dev in self._devices.items()
        ]
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
        )

    async def async_step_defaults(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        snapshots = list(snapshots_from_device(self._device))
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check_defaults(user_input)
            if not errors:
                name = self._device.get("deviceName") or self._device["device"]
                return self.async_create_entry(
                    title=name,
                    data={
                        CONF_API_KEY: self._api_key,
                        CONF_SKU: self._device["sku"],
                        CONF_DEVICE: self._device["device"],
                        CONF_DEVICE_NAME: name,
                    },
                    options={
                        OPT_CALENDAR: user_input[OPT_CALENDAR],
                        OPT_DEFAULT_SNAPSHOT: user_input[OPT_DEFAULT_SNAPSHOT],
                        OPT_DEFAULT_ON: user_input[OPT_DEFAULT_ON].strip(),
                        OPT_DEFAULT_OFF: user_input[OPT_DEFAULT_OFF].strip(),
                        OPT_RULES: [],
                    },
                )

        current: dict[str, Any] = dict(user_input or {})
        if user_input is None and self.hass.states.get(DEFAULT_CALENDAR) is not None:
            current[OPT_CALENDAR] = DEFAULT_CALENDAR
        return self.async_show_form(
            step_id="defaults", data_schema=_defaults_schema(snapshots, current), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return GoveeSchedulerOptionsFlow()


class GoveeSchedulerOptionsFlow(OptionsFlow):
    """Configure: defaults and event rules."""

    def __init__(self) -> None:
        self._editing: str | None = None
        self._snapshots: list[str] | None = None

    # ----- helpers -----------------------------------------------------

    @property
    def _rules(self) -> list[dict[str, Any]]:
        return list(self.config_entry.options.get(OPT_RULES, []))

    def _save(self, **changes: Any) -> ConfigFlowResult:
        return self.async_create_entry(data={**self.config_entry.options, **changes})

    async def _snapshot_names(self) -> list[str]:
        if self._snapshots is None:
            scheduler = getattr(self.config_entry, "runtime_data", None)
            if scheduler is not None:
                names = list(scheduler.snapshots) or list(await scheduler.async_refresh_snapshots())
            else:
                client = GoveeClient(
                    async_get_clientsession(self.hass), self.config_entry.data[CONF_API_KEY]
                )
                try:
                    names = list(
                        await client.get_snapshots(
                            self.config_entry.data[CONF_SKU], self.config_entry.data[CONF_DEVICE]
                        )
                    )
                except GoveeApiError:
                    names = []
            self._snapshots = names
        return self._snapshots

    @staticmethod
    def _rule_label(rule: dict[str, Any]) -> str:
        span = ""
        if rule.get(RULE_DAYS_BEFORE) or rule.get(RULE_DAYS_AFTER):
            span = f", -{rule.get(RULE_DAYS_BEFORE, 0)}/+{rule.get(RULE_DAYS_AFTER, 0)} days"
        return (
            f"{rule[RULE_MATCH]} → {rule[RULE_SNAPSHOT]} "
            f"(priority {rule.get(RULE_PRIORITY, DEFAULT_PRIORITY)}{span})"
        )

    def _rule_choices(self) -> SelectSelector:
        rules = sorted(self._rules, key=lambda r: (r.get(RULE_PRIORITY, DEFAULT_PRIORITY), r[RULE_MATCH].casefold()))
        return SelectSelector(
            SelectSelectorConfig(
                options=[SelectOptionDict(value=r[RULE_ID], label=self._rule_label(r)) for r in rules],
                mode=SelectSelectorMode.LIST,
                sort=False,
            )
        )

    # ----- menu --------------------------------------------------------

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        menu = ["defaults", "add_rule"]
        if self._rules:
            menu += ["edit_rule", "delete_rule"]
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_defaults(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check_defaults(user_input)
            if not errors:
                return self._save(
                    **{
                        OPT_CALENDAR: user_input[OPT_CALENDAR],
                        OPT_DEFAULT_SNAPSHOT: user_input[OPT_DEFAULT_SNAPSHOT],
                        OPT_DEFAULT_ON: user_input[OPT_DEFAULT_ON].strip(),
                        OPT_DEFAULT_OFF: user_input[OPT_DEFAULT_OFF].strip(),
                    }
                )
        current = {**self.config_entry.options, **(user_input or {})}
        return self.async_show_form(
            step_id="defaults",
            data_schema=_defaults_schema(await self._snapshot_names(), current),
            errors=errors,
        )

    # ----- rules -------------------------------------------------------

    async def _rule_form(
        self, step_id: str, user_input: dict[str, Any] | None, existing: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            match = str(user_input.get(RULE_MATCH, "")).strip()
            on_time = str(user_input.get(RULE_ON_TIME) or "").strip()
            off_time = str(user_input.get(RULE_OFF_TIME) or "").strip()
            if not match:
                errors[RULE_MATCH] = "empty_match"
            if on_time and not is_valid_time_spec(on_time):
                errors[RULE_ON_TIME] = "invalid_time"
            if off_time and not is_valid_time_spec(off_time):
                errors[RULE_OFF_TIME] = "invalid_time"
            if not errors:
                rule = {
                    RULE_ID: existing[RULE_ID] if existing else uuid4().hex,
                    RULE_MATCH: match,
                    RULE_SNAPSHOT: user_input[RULE_SNAPSHOT],
                    RULE_DAYS_BEFORE: int(user_input.get(RULE_DAYS_BEFORE) or 0),
                    RULE_DAYS_AFTER: int(user_input.get(RULE_DAYS_AFTER) or 0),
                    RULE_PRIORITY: int(user_input.get(RULE_PRIORITY, DEFAULT_PRIORITY)),
                    RULE_ON_TIME: on_time or None,
                    RULE_OFF_TIME: off_time or None,
                }
                rules = [r for r in self._rules if r[RULE_ID] != rule[RULE_ID]] + [rule]
                return self._save(**{OPT_RULES: rules})

        values = {**(existing or {}), **(user_input or {})}
        snapshot_default = values.get(RULE_SNAPSHOT)
        schema = vol.Schema(
            {
                vol.Required(RULE_MATCH, default=values.get(RULE_MATCH, "")): TextSelector(),
                vol.Required(
                    RULE_SNAPSHOT, **({"default": snapshot_default} if snapshot_default else {})
                ): _snapshot_selector(await self._snapshot_names(), snapshot_default),
                vol.Required(
                    RULE_DAYS_BEFORE, default=values.get(RULE_DAYS_BEFORE, 0)
                ): _days_selector(),
                vol.Required(
                    RULE_DAYS_AFTER, default=values.get(RULE_DAYS_AFTER, 0)
                ): _days_selector(),
                vol.Required(
                    RULE_PRIORITY, default=values.get(RULE_PRIORITY, DEFAULT_PRIORITY)
                ): NumberSelector(
                    NumberSelectorConfig(min=1, max=100, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    RULE_ON_TIME, description={"suggested_value": values.get(RULE_ON_TIME)}
                ): TIME_TEXT,
                vol.Optional(
                    RULE_OFF_TIME, description={"suggested_value": values.get(RULE_OFF_TIME)}
                ): TIME_TEXT,
            }
        )
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)

    async def async_step_add_rule(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._rule_form("add_rule", user_input, None)

    async def async_step_edit_rule(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._editing = user_input[RULE_ID]
            return await self.async_step_edit_rule_form()
        return self.async_show_form(
            step_id="edit_rule",
            data_schema=vol.Schema({vol.Required(RULE_ID): self._rule_choices()}),
        )

    async def async_step_edit_rule_form(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        existing = next((r for r in self._rules if r[RULE_ID] == self._editing), None)
        if existing is None:
            return self.async_abort(reason="rule_not_found")
        return await self._rule_form("edit_rule_form", user_input, existing)

    async def async_step_delete_rule(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            remove = set(user_input.get("rules") or [])
            return self._save(**{OPT_RULES: [r for r in self._rules if r[RULE_ID] not in remove]})
        rules = sorted(self._rules, key=lambda r: r[RULE_MATCH].casefold())
        return self.async_show_form(
            step_id="delete_rule",
            data_schema=vol.Schema(
                {
                    vol.Optional("rules", default=[]): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=r[RULE_ID], label=self._rule_label(r))
                                for r in rules
                            ],
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )
