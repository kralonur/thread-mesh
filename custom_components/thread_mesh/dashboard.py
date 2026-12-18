"""Create a user-owned, full-width Lovelace dashboard once per network."""

import logging

from homeassistant.components import frontend, lovelace, websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.collection import DictStorageCollection

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
CARD_TYPE = "custom:thread-mesh-diagnostics-card"


def _collection(hass: HomeAssistant) -> DictStorageCollection | None:
    # Core exposes the individual dashboards, but keeps the live collection
    # on its list handler. Never open a second writer to lovelace_dashboards.
    command = hass.data.get(websocket_api.DOMAIN, {}).get("lovelace/dashboards/list")
    if not isinstance(command, tuple) or not command:
        return None
    handler = getattr(command[0], "__self__", None)
    collection = getattr(handler, "storage_collection", None)
    return collection if isinstance(collection, DictStorageCollection) else None


def dashboard_supported(hass: HomeAssistant) -> bool:
    """Leave manual setup available if Core changes how it exposes dashboards."""
    return _collection(hass) is not None


def _network_sensor(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.unique_id}_network")


async def async_has_dashboard(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Recognize existing panel cards, including after a reinstall."""
    entity_id = _network_sensor(hass, entry)
    single_network = len(hass.config_entries.async_entries(DOMAIN)) == 1
    for path, dashboard in tuple(hass.data[lovelace.LOVELACE_DATA].dashboards.items()):
        if not path or "thread-mesh" not in path or dashboard.mode != lovelace.MODE_STORAGE:
            continue
        try:
            config = await dashboard.async_load(False)
        except HomeAssistantError:
            continue
        if not isinstance(config, dict):
            continue
        for view in config.get("views") or []:
            if not isinstance(view, dict):
                continue
            for card in view.get("cards") or []:
                if not isinstance(card, dict) or card.get("type") != CARD_TYPE:
                    continue
                target = card.get("entity")
                if (target and target == entity_id) or (not target and single_network):
                    return True
    return False


async def async_create_dashboard(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Create a regular editable dashboard without writing to any existing one."""
    collection = _collection(hass)
    entity_id = _network_sensor(hass, entry)
    if collection is None or not entity_id or hass.states.get(entity_id) is None:
        return False
    try:
        if await async_has_dashboard(hass, entry):
            return True
        dashboards = hass.data[lovelace.LOVELACE_DATA].dashboards
        path = "thread-mesh"
        number = 1
        while path in dashboards or frontend.async_panel_exists(hass, path):
            number += 1
            path = f"thread-mesh-{number}"
        item = await collection.async_create_item(
            {
                "url_path": path,
                "title": "Thread Mesh" if number == 1 else f"Thread Mesh · {entry.title}",
                "icon": "mdi:graph-outline",
                "show_in_sidebar": True,
            }
        )
        card = {"type": CARD_TYPE, "entity": entity_id}
        view = {"type": "panel", "title": entry.title, "cards": [card]}
        try:
            await dashboards[path].async_save({"views": [view]})
        except Exception:
            await collection.async_delete_item(item["id"])
            raise
    except Exception:
        _LOGGER.exception("Could not create the Thread Mesh dashboard")
        return False
    return True
