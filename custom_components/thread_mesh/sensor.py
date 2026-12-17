"""One network sensor for the card, one signal sensor per Thread device."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import MeshCoordinator, MeshData
from .mesh import Link, display_name, serialize, weakest

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[MeshCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def discover() -> None:
        new = [
            NodeSignal(coordinator, ext)
            for ext in coordinator.data.nodes
            if ext not in known and ext != coordinator.data.border_router
        ]
        known.update(sensor.ext for sensor in new)
        if new:
            async_add_entities(new)

    async_add_entities([NetworkSensor(coordinator)])
    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


def node_signal(data: MeshData, ext: str) -> tuple[int | None, Link | None]:
    """The parent link for a child; the weakest router link for a router."""
    node = data.nodes[ext]
    links = [link for link in data.links if ext in (link.a, link.b)]
    if node.parent:
        link = next((x for x in links if {x.a, x.b} == {ext, node.parent}), None)
        return (weakest(link) if link else None), link
    measured = [(weakest(x), x) for x in links if not x.child and weakest(x) is not None]
    if not measured:
        return None, None
    return min(measured, key=lambda item: item[0])


class NetworkSensor(CoordinatorEntity[MeshCoordinator], SensorEntity):
    """Node count; the full graph lives in attributes for the card."""

    _attr_has_entity_name = True
    _attr_translation_key = "network"
    _attr_icon = "mdi:graph-outline"
    _unrecorded_attributes = frozenset({"nodes", "links", "border_router", "updated"})

    def __init__(self, coordinator: MeshCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_network"
        self._attr_device_info = dr.DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)},
            name=entry.title,
            manufacturer="OpenThread",
            model="Border Router",
            entry_type=dr.DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.nodes)

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data
        return {
            **serialize(data.nodes, data.links),
            "border_router": data.border_router,
            "updated": data.updated,
        }


class NodeSignal(CoordinatorEntity[MeshCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "signal"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: MeshCoordinator, ext: str) -> None:
        super().__init__(coordinator)
        self.ext = ext
        node = coordinator.data.nodes[ext]
        self._attr_unique_id = f"{ext}_signal"
        if node.device_id:
            self.device_entry = dr.async_get(coordinator.hass).async_get(node.device_id)
        else:
            self._attr_device_info = dr.DeviceInfo(
                identifiers={(DOMAIN, ext)},
                name=display_name(node),
                model=node.vendor,
                via_device=(DOMAIN, coordinator.config_entry.unique_id),
            )

    @property
    def available(self) -> bool:
        return super().available and self.ext in self.coordinator.data.nodes

    @property
    def native_value(self) -> int | None:
        return node_signal(self.coordinator.data, self.ext)[0]

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data
        node = data.nodes[self.ext]
        _, link = node_signal(data, self.ext)
        peer = None
        if link:
            peer_ext = link.b if link.a == self.ext else link.a
            peer = display_name(data.nodes[peer_ext]) if peer_ext in data.nodes else peer_ext
        return {
            "extended_address": self.ext,
            "role": node.role,
            "rloc16": None if node.rloc16 is None else f"0x{node.rloc16:04x}",
            "router_id": node.router_id,
            "peer": peer,
        }
