"""One network sensor for the card, one signal sensor per Thread device."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.loader import async_get_loaded_integration

from .const import CONF_LINKS, DOMAIN
from .coordinator import MeshCoordinator, MeshData
from .history import DAY
from .mesh import Link, display_name, serialize, weakest

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[MeshCoordinator],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    link_sensors = entry.options.get(CONF_LINKS, False)
    known: set = set()

    @callback
    def discover() -> None:
        data = coordinator.data
        new: list[SensorEntity] = []
        for ext in data.nodes:
            if ext not in known and ext != data.border_router:
                known.add(ext)
                new.append(NodeSignal(coordinator, ext))
        if link_sensors:
            for link in data.links:
                for observer, peer in ((link.a, link.b), (link.b, link.a)):
                    side = link.sides.get(observer)
                    key = (observer, peer)
                    if side and side.rssi is not None and key not in known:
                        known.add(key)
                        new.append(LinkSignal(coordinator, observer, peer))
        if new:
            async_add_entities(new)

    async_add_entities([NetworkSensor(coordinator)])
    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


def _sensor_key(coordinator: MeshCoordinator, ext: str) -> str:
    """Scope new Matter sensors to the network; preserve existing OTBR IDs."""
    return ext if coordinator.otbr else f"{coordinator.config_entry.unique_id}_{ext}"


def _device_info(coordinator: MeshCoordinator, ext: str) -> dict:
    """Attach to the Matter device when there is one, else to our own device."""
    node = coordinator.data.nodes[ext]
    if node.device_id:
        return {"device_entry": dr.async_get(coordinator.hass).async_get(node.device_id)}
    if ext == coordinator.data.border_router:
        return {
            "_attr_device_info": dr.DeviceInfo(
                identifiers={(DOMAIN, coordinator.config_entry.unique_id)}
            )
        }
    return {
        "_attr_device_info": dr.DeviceInfo(
            identifiers={(DOMAIN, _sensor_key(coordinator, ext))},
            name=display_name(node),
            model=node.vendor,
        )
    }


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
    _unrecorded_attributes = frozenset(
        {
            "nodes",
            "links",
            "border_router",
            "updated",
            "network",
            "scan",
            "snapshots",
            "findings",
            "integration_version",
        }
    )

    def __init__(self, coordinator: MeshCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_network"
        self._version = str(async_get_loaded_integration(coordinator.hass, DOMAIN).version)
        self._attr_device_info = dr.DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)},
            name=entry.title,
            manufacturer="OpenThread" if coordinator.otbr else None,
            model="Border Router" if coordinator.otbr else "Thread network (Matter)",
            entry_type=dr.DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> int | None:
        data = self.coordinator.data
        return len(data.nodes) if data.scan["status"] != "failed" else None

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data
        history = self.coordinator.history
        return {
            **serialize(data.nodes, data.links),
            "snapshots": [
                s["updated"]
                for s in history.get("samples", [])
                if data.updated - DAY <= s["updated"] < data.updated
            ],
            "findings": history.get("findings", []) if data.scan["status"] == "ok" else [],
            "border_router": data.border_router,
            "network": self.coordinator.config_entry.title,
            "integration_version": self._version,
            "updated": data.updated,
            "scan": data.scan,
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
        self._attr_unique_id = f"{_sensor_key(coordinator, ext)}_signal"
        for name, value in _device_info(coordinator, ext).items():
            setattr(self, name, value)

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


class LinkSignal(CoordinatorEntity[MeshCoordinator], SensorEntity):
    """How one device hears one neighbor: a stable history per link direction."""

    _attr_has_entity_name = True
    _attr_translation_key = "link_rssi"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: MeshCoordinator, observer: str, peer: str) -> None:
        super().__init__(coordinator)
        self.observer = observer
        self.peer = peer
        nodes = coordinator.data.nodes
        self._attr_unique_id = f"{_sensor_key(coordinator, observer)}_{peer}_rssi"
        self._attr_translation_placeholders = {
            "peer": display_name(nodes[peer]) if peer in nodes else peer[-4:]
        }
        for name, value in _device_info(coordinator, observer).items():
            setattr(self, name, value)

    def _side(self):
        for link in self.coordinator.data.links:
            if {link.a, link.b} == {self.observer, self.peer}:
                return link.sides.get(self.observer)
        return None

    @property
    def native_value(self) -> int | None:
        side = self._side()
        return side.rssi if side else None

    @property
    def extra_state_attributes(self) -> dict:
        side = self._side()
        return {
            "peer_extended_address": self.peer,
            "link_quality": side.lq if side else None,
            "frame_error_rate": side.error_rate if side else None,
        }
