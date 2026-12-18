"""Discover commissioned Thread networks and read only their Matter devices."""

import asyncio
import base64
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .mesh import MATTER_ROLES, MatterInfo, parse_rloc

_LOGGER = logging.getLogger(__name__)
NAME_PATH = "0/53/2"
PAN_PATH = "0/53/4"  # ExtendedPanId, not the short PAN ID or the partition ID.
MATTER_TIMEOUT = 15
MATTER_CONCURRENCY = 6
ROLE_PATH = "0/53/1"
TABLE_PATH = "0/53/7"
ROUTE_PATH = "0/53/8"
RLOC_PATH = "0/53/64"


def pan_id(value: Any) -> str | None:
    """OTBR uses hexadecimal text; Matter uses an unsigned 64-bit integer."""
    if isinstance(value, str):
        try:
            value = int(value, 16)
        except ValueError:
            return None
    if type(value) is int and 0 < value < (1 << 64) - 1:
        return f"{value:016x}"
    return None


def _thread_ext(attributes: dict) -> str | None:
    """Extended address from General Diagnostics NetworkInterfaces (type 4 = Thread)."""
    for iface in attributes.get("0/51/0") or ():
        if not isinstance(iface, dict) or iface.get("7") != 4:
            continue
        try:
            raw = base64.b64decode(iface["4"], validate=True)
        except (KeyError, TypeError, ValueError):
            continue
        if len(raw) == 8:
            return raw.hex()
    return None


@dataclass
class ThreadDevice:
    entry_id: str
    client: Any
    node: Any
    pan: str
    ext: str


def thread_devices(hass: HomeAssistant) -> Iterator[ThreadDevice]:
    """Use cached attributes for discovery. Never poll unrelated fabrics or networks."""
    for entry in hass.config_entries.async_loaded_entries("matter"):
        try:
            client = entry.runtime_data.adapter.matter_client
            if client.server_info is None:
                continue
            nodes = client.get_nodes()
        except (AttributeError, RuntimeError) as err:
            _LOGGER.debug("Matter client unavailable: %s", err)
            continue
        for node in nodes:
            attrs = node.node_data.attributes
            ext = _thread_ext(attrs)
            pan = pan_id(attrs.get(PAN_PATH))
            if ext and pan:
                yield ThreadDevice(entry.entry_id, client, node, pan, ext)


def networks(hass: HomeAssistant) -> dict[str, str]:
    """Names are only display labels, never network identifiers."""
    found = {}
    for device in thread_devices(hass):
        name = device.node.node_data.attributes.get(NAME_PATH)
        found[device.pan] = name or found.get(device.pan, "Thread")
    return found


async def read_matter(hass: HomeAssistant, pan: str, deadline: float) -> list[MatterInfo]:
    selected = {}
    for device in thread_devices(hass):
        if device.pan == pan and (device.ext not in selected or device.node.available):
            selected[device.ext] = device
    if not selected:
        return []

    from homeassistant.components.matter.helpers import get_node_device_identifier

    registry = dr.async_get(hass)
    slots = asyncio.Semaphore(MATTER_CONCURRENCY)

    async def read(device: ThreadDevice) -> MatterInfo | None:
        client, node, ext = device.client, device.node, device.ext
        attrs = node.node_data.attributes
        record = registry.async_get_device_by_identifier(
            get_node_device_identifier(client.server_info, node.node_id), device.entry_id
        )
        name = (record.name_by_user or record.name) if record else None
        info = MatterInfo(
            ext,
            name or f"Matter node {node.node_id}",
            record.id if record else None,
            parse_rloc(attrs.get(RLOC_PATH)),
            MATTER_ROLES.get(attrs.get(ROLE_PATH)),
            None,
            "offline" if not node.available else "timeout",
        )
        if not node.available:
            return info
        async with slots:
            remaining = deadline - time.monotonic()
            if remaining <= 1:
                info.status = "skipped"
                return info
            try:
                async with asyncio.timeout(min(MATTER_TIMEOUT, remaining)):
                    result = await client.read_attribute(
                        node.node_id, [PAN_PATH, ROLE_PATH, TABLE_PATH, ROUTE_PATH, RLOC_PATH]
                    )
            except TimeoutError:
                return info
            except Exception as err:  # noqa: BLE001 - the client raises many types
                _LOGGER.debug("Matter node %s read failed: %r", node.node_id, err)
                info.status = "error"
                return info
        if isinstance(result, dict):
            # The device may have joined a different network since discovery.
            if pan_id(result.get(PAN_PATH, attrs.get(PAN_PATH))) != pan:
                return None
            if isinstance(result.get(TABLE_PATH), list) and all(
                isinstance(row, dict) for row in result[TABLE_PATH]
            ):
                info.neighbors = result[TABLE_PATH]
                info.status = "ok"
            else:
                info.status = "unsupported"
            if isinstance(result.get(ROUTE_PATH), list):
                info.routes = result[ROUTE_PATH]
            info.role = MATTER_ROLES.get(result.get(ROLE_PATH), info.role)
            info.rloc16 = parse_rloc(result.get(RLOC_PATH, info.rloc16))
        return info

    results = await asyncio.gather(*(read(device) for device in selected.values()))
    return [info for info in results if info]
