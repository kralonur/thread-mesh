"""Support data built from aggregate counts, never raw OTBR or Matter responses."""

from collections import Counter

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_INTERVAL, CONF_LINKS, DEFAULT_INTERVAL
from .coordinator import MeshCoordinator


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry[MeshCoordinator]
) -> dict:
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "interval_minutes": entry.options.get(CONF_INTERVAL, DEFAULT_INTERVAL),
        "matter": coordinator.use_matter,
        "link_sensors": entry.options.get(CONF_LINKS, False),
        "last_update_success": coordinator.last_update_success,
        "scan": {
            k: data.scan[k]
            for k in (
                "source",
                "status",
                "expected",
                "responded",
                "extended",
                "otbr_unavailable",
                "matter_expected",
                "matter_responded",
            )
            if k in data.scan
        },
        "roles": dict(Counter(node.role for node in data.nodes.values())),
        "matter_status": dict(
            Counter(node.matter_status for node in data.nodes.values() if node.matter_status)
        ),
        "links": len(data.links),
        "rssi_directions": sum(
            side.rssi is not None for link in data.links for side in link.sides.values()
        ),
        "reported_next_hops": sum(
            "next_hop" in route for n in data.nodes.values() for route in n.routes.values()
        ),
        "snapshots": len(coordinator.history.get("samples", [])),
    }
