"""Poll the border router and, if available, Matter neighbor tables."""

import asyncio
import base64
import logging
import time
from dataclasses import dataclass
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_INTERVAL, CONF_MATTER, CONF_URL, DEFAULT_INTERVAL, DOMAIN
from .mesh import MATTER_ROLES, Link, MatterInfo, Mesh, Node, parse_rloc
from .otbr import OtbrClient, OtbrError, diagnostic_task

_LOGGER = logging.getLogger(__name__)

# Basic TLVs every Thread device answers. MeshDiag queries (children, routerNeighbors)
# are newer and some routers ignore them, so they go in a separate task.
BASIC = ["extAddress", "rloc16", "route", "childTable", "vendorName", "vendorModel"]
MESHDIAG = ["extAddress", "children", "routerNeighbors"]
TASK_TIMEOUT = 20
POLL_BUDGET = 100
MATTER_TIMEOUT = 15
MATTER_CONCURRENCY = 6
ROLE_PATH = "0/53/1"
TABLE_PATH = "0/53/7"
ROUTE_PATH = "0/53/8"
RLOC_PATH = "0/53/64"


@dataclass
class MeshData:
    nodes: dict[str, Node]
    links: list[Link]
    border_router: str | None
    updated: float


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


class MeshCoordinator(DataUpdateCoordinator[MeshData]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=entry.options.get(CONF_INTERVAL, DEFAULT_INTERVAL)),
        )
        self.otbr = OtbrClient(async_get_clientsession(hass), entry.data[CONF_URL])
        self.use_matter = entry.options.get(CONF_MATTER, True)

    async def _async_update_data(self) -> MeshData:
        deadline = time.monotonic() + POLL_BUDGET
        try:
            br = await self.otbr.node()
        except OtbrError as err:
            raise UpdateFailed(f"Border router unreachable: {err}") from err
        leader = (br.get("leaderData") or {}).get("leaderRouterId")
        br_rloc = parse_rloc(br.get("rloc16"))

        mesh = Mesh()
        matter_task = asyncio.create_task(self._matter(deadline)) if self.use_matter else None
        try:
            await self._otbr(mesh, br_rloc, leader, deadline)
        finally:
            infos = await matter_task if matter_task else []
        for info in infos:
            mesh.add_matter(info)
        nodes, links = mesh.build()
        br_ext = str(br.get("extAddress") or "").lower() or None
        if br_ext in nodes:
            nodes[br_ext].border_router = True
        return MeshData(nodes, links, br_ext, time.time())

    async def _otbr(self, mesh: Mesh, br_rloc: int | None, leader: int | None, deadline: float):
        if br_rloc is None:
            return
        # The border router first, to learn the router ids it can route to.
        first = await self._run(
            [diagnostic_task(f"0x{br_rloc:04x}", BASIC + MESHDIAG[1:], TASK_TIMEOUT)], deadline
        )
        if first[0]:
            mesh.add_otbr(first[0], border_router=True, leader_router_id=leader)
        own = br_rloc >> 10
        routers = sorted(
            {
                r["routeId"]
                for r in ((first[0] or {}).get("route") or {}).get("routeData") or ()
                if type(r.get("routeId")) is int and r["routeId"] != own
            }
        )
        tasks = []
        for rid in routers:
            dest = f"0x{rid << 10:04x}"
            tasks.append(diagnostic_task(dest, BASIC, TASK_TIMEOUT))
            tasks.append(diagnostic_task(dest, MESHDIAG, TASK_TIMEOUT))
        if not tasks:
            return
        results = await self._run(tasks, deadline)
        for i in range(0, len(results), 2):
            basic, meshdiag = results[i], results[i + 1]
            rloc = routers[i // 2] << 10
            if basic:
                mesh.add_otbr(basic, border_router=False, leader_router_id=leader)
            if meshdiag:
                mesh.add_otbr(
                    {**meshdiag, "rloc16": rloc}, border_router=False, leader_router_id=leader
                )
            if not basic and not meshdiag:
                _LOGGER.debug("Router 0x%04x did not answer diagnostics", rloc)

    async def _run(self, tasks: list[dict], deadline: float) -> list[dict | None]:
        try:
            return await self.otbr.run(tasks, deadline)
        except OtbrError as err:
            _LOGGER.debug("Diagnostic tasks failed: %s", err)
            return [None] * len(tasks)

    async def _matter(self, deadline: float) -> list[MatterInfo]:
        entries = self.hass.config_entries.async_loaded_entries("matter")
        if not entries:
            return []
        try:
            from homeassistant.components.matter.helpers import get_node_device_identifier

            client = entries[0].runtime_data.adapter.matter_client
            server = client.server_info
            nodes = client.get_nodes()
        except (AttributeError, ImportError) as err:
            _LOGGER.debug("Matter client unavailable: %s", err)
            return []
        if server is None:
            return []
        registry = dr.async_get(self.hass)
        slots = asyncio.Semaphore(MATTER_CONCURRENCY)

        async def read(node) -> MatterInfo | None:
            attrs = node.node_data.attributes
            ext = _thread_ext(attrs)
            if ext is None:
                return None
            record = registry.async_get_device_by_identifier(
                get_node_device_identifier(server, node.node_id), entries[0].entry_id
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
                            node.node_id, [ROLE_PATH, TABLE_PATH, ROUTE_PATH, RLOC_PATH]
                        )
                except TimeoutError:
                    return info
                except Exception as err:  # noqa: BLE001 - the client raises many types
                    _LOGGER.debug("Matter node %s read failed: %r", node.node_id, err)
                    info.status = "error"
                    return info
            if isinstance(result, dict):
                if isinstance(result.get(TABLE_PATH), list):
                    info.neighbors = result[TABLE_PATH]
                    info.status = "ok"
                else:
                    info.status = "unsupported"
                if isinstance(result.get(ROUTE_PATH), list):
                    info.routes = result[ROUTE_PATH]
                info.role = MATTER_ROLES.get(result.get(ROLE_PATH), info.role)
                info.rloc16 = parse_rloc(result.get(RLOC_PATH)) or info.rloc16
            return info

        results = await asyncio.gather(*(read(node) for node in nodes))
        return [info for info in results if info]
