"""Thread Mesh: per-link signal diagnostics from Matter and OpenThread."""

from pathlib import Path

import probatio
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import frontend, persistent_notification, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .const import CONF_CREATE_DASHBOARD, DOMAIN
from .coordinator import MeshCoordinator, history_store
from .dashboard import async_create_dashboard
from .history import DAY

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = (Platform.SENSOR,)
CARD = "thread-mesh-card.js"
CARD_URL = f"/{DOMAIN}/{CARD}"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    websocket_api.async_register_command(hass, snapshot)
    path = Path(__file__).with_name(CARD)
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(path), True)])
    version = (await async_get_integration(hass, DOMAIN)).version
    frontend.add_extra_js_url(hass, f"{CARD_URL}?v={version}")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry[MeshCoordinator]) -> bool:
    coordinator = MeshCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if CONF_CREATE_DASHBOARD in entry.options:
        # One-shot request: never recreate a deleted dashboard on reload.
        options = dict(entry.options)
        if options.pop(CONF_CREATE_DASHBOARD) and not await async_create_dashboard(hass, entry):
            persistent_notification.async_create(
                hass,
                "Your network is configured, but the dashboard couldn't be created. "
                "Retry in Thread Mesh → Configure or add the Thread Mesh Diagnostics card manually.",
                title="Thread Mesh",
            )
        hass.config_entries.async_update_entry(entry, options=options)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry[MeshCoordinator]) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await history_store(hass, entry).async_remove()


@websocket_api.websocket_command(
    {
        "type": "thread_mesh/snapshot",
        probatio.Required("entity_id"): cv.entity_id,
        probatio.Required("updated"): probatio.Coerce(float),
    }
)
@callback
def snapshot(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Serve one saved graph only to readers of its network sensor."""
    entity_id = msg["entity_id"]
    if not connection.user.permissions.check_entity(entity_id, POLICY_READ):
        connection.send_error(msg["id"], websocket_api.ERR_UNAUTHORIZED, "Access denied")
        return
    entity = er.async_get(hass).async_get(entity_id)
    entry = (
        hass.config_entries.async_get_entry(entity.config_entry_id)
        if entity and entity.config_entry_id
        else None
    )
    if (
        entry
        and entry.domain == DOMAIN
        and entry.state is ConfigEntryState.LOADED
        and entity.unique_id == f"{entry.unique_id}_network"
    ):
        coordinator = entry.runtime_data
        for sample in coordinator.history.get("samples", []):
            if (
                sample["updated"] == msg["updated"]
                and sample["updated"] >= coordinator.data.updated - DAY
            ):
                connection.send_result(msg["id"], sample)
                return
    connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "Snapshot not available")
