"""Minimal client for the Govee Open API (v2, router endpoints)."""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

import aiohttp

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://openapi.api.govee.com/router/api/v1"
TIMEOUT = aiohttp.ClientTimeout(total=20)

CAP_ON_OFF = "devices.capabilities.on_off"
CAP_DYNAMIC_SCENE = "devices.capabilities.dynamic_scene"
INSTANCE_POWER = "powerSwitch"
INSTANCE_SNAPSHOT = "snapshot"


class GoveeApiError(Exception):
    """The Govee API returned an error or could not be reached."""


class GoveeAuthError(GoveeApiError):
    """The API key was rejected."""


def snapshots_from_device(device: dict[str, Any]) -> dict[str, int]:
    """Return {snapshot name: snapshot value} from a device entry of /user/devices."""
    for cap in device.get("capabilities") or []:
        if cap.get("instance") != INSTANCE_SNAPSHOT:
            continue
        options = (cap.get("parameters") or {}).get("options") or []
        result: dict[str, int] = {}
        for opt in options:
            name = opt.get("name")
            value = opt.get("value")
            if name is None or value is None:
                continue
            if isinstance(value, dict):
                # Some devices wrap the id; take the first numeric field.
                value = next((v for v in value.values() if isinstance(v, int)), None)
                if value is None:
                    continue
            result[str(name)] = int(value)
        return result
    return {}


def has_snapshots(device: dict[str, Any]) -> bool:
    """Whether the device exposes the snapshot capability."""
    return any(
        cap.get("instance") == INSTANCE_SNAPSHOT for cap in device.get("capabilities") or []
    )


class GoveeClient:
    """Talks to the Govee cloud API with one API key."""

    def __init__(self, session: aiohttp.ClientSession, api_key: str) -> None:
        self._session = session
        self._api_key = api_key

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        headers = {"Govee-API-Key": self._api_key, "Content-Type": "application/json"}
        try:
            async with self._session.request(
                method, BASE_URL + path, headers=headers, json=payload, timeout=TIMEOUT
            ) as resp:
                if resp.status in (401, 403):
                    raise GoveeAuthError("Govee rejected the API key")
                if resp.status == 429:
                    raise GoveeApiError("Govee API rate limit reached")
                data = await resp.json(content_type=None)
                status = resp.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise GoveeApiError(f"Could not reach Govee: {err}") from err

        if not isinstance(data, dict):
            raise GoveeApiError(f"Unexpected response from Govee (HTTP {status})")
        code = data.get("code")
        if code in (401, 403):
            raise GoveeAuthError("Govee rejected the API key")
        if status != 200 or (code is not None and code != 200):
            msg = data.get("msg") or data.get("message") or "unknown error"
            raise GoveeApiError(f"Govee API error {code or status}: {msg}")
        return data

    async def get_devices(self) -> list[dict[str, Any]]:
        """Return every device on the account, with its capabilities."""
        data = await self._request("GET", "/user/devices")
        return list(data.get("data") or [])

    async def get_snapshots(self, sku: str, device: str) -> dict[str, int]:
        """Return the snapshots saved for one device, as {name: value}."""
        for dev in await self.get_devices():
            if dev.get("device") == device and dev.get("sku") == sku:
                return snapshots_from_device(dev)
        raise GoveeApiError(f"Device {device} ({sku}) is no longer on this Govee account")

    async def _control(
        self, sku: str, device: str, cap_type: str, instance: str, value: Any
    ) -> None:
        payload = {
            "requestId": str(uuid4()),
            "payload": {
                "sku": sku,
                "device": device,
                "capability": {"type": cap_type, "instance": instance, "value": value},
            },
        }
        data = await self._request("POST", "/device/control", payload)
        state = (data.get("capability") or {}).get("state") or {}
        if state.get("status") == "failure":
            raise GoveeApiError(
                f"Govee refused {instance}={value} (error {state.get('errorCode')})"
            )

    async def set_power(self, sku: str, device: str, on: bool) -> None:
        """Switch the device on or off."""
        await self._control(sku, device, CAP_ON_OFF, INSTANCE_POWER, 1 if on else 0)

    async def set_snapshot(self, sku: str, device: str, value: int) -> None:
        """Apply a saved snapshot."""
        await self._control(sku, device, CAP_DYNAMIC_SCENE, INSTANCE_SNAPSHOT, int(value))
