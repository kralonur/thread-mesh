"""Poll a single Thread network through Matter, OTBR or both."""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_INTERVAL, CONF_MATTER, CONF_PAN, CONF_URL, DEFAULT_INTERVAL, DOMAIN
from .history import DAY, record
from .matter import pan_id, read_matter
from .mesh import Link, Mesh, Node, parse_rloc, serialize
from .otbr import OtbrClient, OtbrError, diagnostic_task

_LOGGER = logging.getLogger(__name__)

# Basic TLVs every Thread device answers. MeshDiag queries (children, routerNeighbors)
# are newer and some routers ignore them, so they go in a separate task.
CORE = ["extAddress", "rloc16", "route", "childTable"]
BASIC = [*CORE, "vendorName", "vendorModel"]
MESHDIAG = ["extAddress", "children", "routerNeighbors"]
ENHANCED = ["extAddress", "rloc16", "enhancedRoute"]
TASK_TIMEOUT = 20
RETRY_TIMEOUT = 8
POLL_BUDGET = 100


@dataclass
class MeshData:
    nodes: dict[str, Node]
    links: list[Link]
    border_router: str | None
    updated: float
    scan: dict


def _routes(diag: dict) -> list | None:
    route = diag.get("route")
    rows = route.get("routeData") if isinstance(route, dict) else None
    return rows if isinstance(rows, list) and all(isinstance(row, dict) for row in rows) else None


def _extended(diag: dict) -> bool:
    return any(isinstance(diag.get(key), list) for key in ("children", "routerNeighbors"))


def history_store(hass: HomeAssistant, entry: ConfigEntry) -> Store:
    return Store(
        hass,
        1,
        f"{DOMAIN}.{entry.entry_id}",
        private=True,
        atomic_writes=True,
        serialize_in_event_loop=False,
    )


class MeshCoordinator(DataUpdateCoordinator[MeshData]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=entry.options.get(CONF_INTERVAL, DEFAULT_INTERVAL)),
        )
        url = entry.data.get(CONF_URL)
        self.otbr = OtbrClient(async_get_clientsession(hass), url) if url else None
        self.pan = entry.data.get(CONF_PAN)
        self.use_matter = not self.otbr or entry.options.get(CONF_MATTER, True)
        self._store = history_store(hass, entry)
        self.history: dict = {}
        self._enhanced_supported: bool | None = None

    async def _async_setup(self) -> None:
        saved = await self._store.async_load()
        if saved and saved["matter"] == self.use_matter:
            self.history = saved["history"]
        elif saved:
            # Changing data sources can look like devices leaving or joining.
            await self._store.async_remove()

    async def _async_update_data(self) -> MeshData:
        deadline = time.monotonic() + POLL_BUDGET
        br = {}
        if self.otbr:
            try:
                candidate = await self.otbr.node()
                pan = pan_id(candidate.get("extPanId"))
                if str(candidate.get("extAddress", "")).lower() != self.config_entry.unique_id:
                    raise OtbrError("Border router identity changed")
                if self.pan and pan != self.pan:
                    raise OtbrError("Thread network identity changed or unavailable")
                if not self.pan and pan:
                    # Pin pre-0.8 entries without changing existing entity IDs.
                    self.pan = pan
                    self.hass.config_entries.async_update_entry(
                        self.config_entry, data={**self.config_entry.data, CONF_PAN: pan}
                    )
                br = candidate
            except OtbrError as err:
                if not self.use_matter or not self.pan:
                    raise UpdateFailed(f"Border router unavailable: {err}") from err
                _LOGGER.debug("Using Matter only: %s", err)

        mesh = Mesh()
        task = (
            asyncio.create_task(read_matter(self.hass, self.pan, deadline))
            if self.use_matter and self.pan
            else None
        )
        try:
            if self.otbr:
                scan = await self._otbr(
                    mesh,
                    parse_rloc(br.get("rloc16")),
                    (br.get("leaderData") or {}).get("leaderRouterId"),
                    deadline,
                )
        finally:
            infos = await task if task else []
        for info in infos:
            mesh.add_matter(info)
        responded = sum(info.status == "ok" for info in infos)
        if not self.otbr:
            status = "ok" if responded == len(infos) else "partial"
            scan = {
                "source": "matter",
                "expected": len(infos),
                "responded": responded,
                "extended": None,
                "status": status if responded else "failed",
            }
        elif infos or not br:
            scan.update(source="combined", matter_expected=len(infos), matter_responded=responded)
            if not br:
                scan["otbr_unavailable"] = True
            if scan["status"] == "failed" and responded:
                scan["status"] = "partial"
        else:
            scan["source"] = "otbr"
        nodes, links = mesh.build()
        br_ext = str(br.get("extAddress") or "").lower() or None
        if br_ext in nodes:
            nodes[br_ext].border_router = True
        updated = time.time()
        if scan["status"] == "ok":
            snapshot = {**serialize(nodes, links), "border_router": br_ext, "updated": updated}
            history, changes, alerts = record(self.history, snapshot)
            await self._store.async_save({"matter": self.use_matter, "history": history})
            self.history = history
            for event, items in (("change", changes), ("alert", alerts)):
                for item in items:
                    self.hass.bus.async_fire(
                        f"{DOMAIN}_{event}",
                        {"entry_id": self.config_entry.entry_id, "time": updated, **item},
                    )
        samples = self.history.get("samples", [])
        scan["last_success"] = samples[0]["updated"] if samples else None
        scan["changes"] = [
            c for c in self.history.get("changes", []) if c["time"] >= updated - DAY
        ][:20]
        return MeshData(nodes, links, br_ext, updated, scan)

    async def _otbr(
        self, mesh: Mesh, br_rloc: int | None, leader: int | None, deadline: float
    ) -> dict:
        scan = {"expected": None, "responded": 0, "extended": 0, "status": "failed"}
        if br_rloc is None or br_rloc >= 0xFC00:
            return scan
        dest = f"0x{br_rloc:04x}"
        (first,) = await self._run(
            [diagnostic_task(dest, BASIC + MESHDIAG[1:], TASK_TIMEOUT)], deadline
        )
        br = first or {}
        if _routes(br) is None or not br.get("extAddress"):
            # Keep the POSTs separate: some builds reject a whole batch for one unknown TLV.
            (basic,) = await self._run([diagnostic_task(dest, BASIC, TASK_TIMEOUT)], deadline)
            br.update(basic or {})
            if not _extended(br):
                (extra,) = await self._run(
                    [diagnostic_task(dest, MESHDIAG, TASK_TIMEOUT)], deadline
                )
                br.update(extra or {})

        routes = _routes(br)
        routers = sorted(
            {
                rid << 10
                for row in routes or ()
                if type(rid := row.get("routeId")) is int and 0 <= rid < 63 and rid != br_rloc >> 10
            }
        )
        if routes is not None:
            scan["expected"] = len(routers) + 1
        diagnostics = {br_rloc: br}
        if routers:
            # A rejected MeshDiag batch must not discard the basic results.
            for types in (BASIC, MESHDIAG):
                tasks = [diagnostic_task(f"0x{addr:04x}", types, TASK_TIMEOUT) for addr in routers]
                for addr, result in zip(routers, await self._run(tasks, deadline), strict=True):
                    if result:
                        diagnostics.setdefault(addr, {}).update(result)

        # Some routers answer a standalone request without vendor TLVs but miss
        # one or both batches. Keep any good tables and respect the scan budget.
        for addr in routers:
            diag = diagnostics.get(addr, {})
            if _routes(diag) is not None and _extended(diag) and diag.get("extAddress"):
                continue
            if deadline - time.monotonic() < RETRY_TIMEOUT:
                break
            task = diagnostic_task(f"0x{addr:04x}", CORE + MESHDIAG[1:], RETRY_TIMEOUT)
            (retry,) = await self._run([task], deadline)
            if not retry or not retry.get("extAddress"):
                continue
            if not diag.get("extAddress"):
                diagnostics[addr] = retry
            elif diag["extAddress"] == retry["extAddress"]:
                diagnostics[addr] = {**retry, **diag}

        await self._enhanced(diagnostics, br_rloc, deadline)
        complete = 0
        for addr, diag in diagnostics.items():
            if _routes(diag) is None:
                diag.pop("route", None)
            for key in ("children", "routerNeighbors", "childTable"):
                rows = diag.get(key)
                if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                    diag.pop(key, None)
            if "route" not in diag and not _extended(diag) and "childTable" not in diag:
                continue  # An extAddress alone is not a diagnostic result.
            diag["rloc16"] = addr
            if not mesh.add_otbr(diag, border_router=addr == br_rloc, leader_router_id=leader):
                continue
            scan["responded"] += 1
            if _extended(diag):
                scan["extended"] += 1
                if "route" in diag:
                    complete += 1
        if scan["responded"]:
            scan["status"] = "ok" if complete == scan["expected"] else "partial"
        return scan

    async def _enhanced(self, diagnostics: dict[int, dict], br_rloc: int, deadline: float) -> None:
        """Probe TLV 37 locally first. Never risk the regular tasks on an unknown type."""
        if self._enhanced_supported is False or _routes(diagnostics[br_rloc]) is None:
            return
        addresses = [addr for addr, diag in diagnostics.items() if _routes(diag) is not None]
        # On subsequent scans all supported requests can share a single POST.
        batches = [addresses] if self._enhanced_supported else [[br_rloc], addresses[1:]]
        for batch in batches:
            if not batch or time.monotonic() >= deadline:
                return
            tasks = [diagnostic_task(f"0x{addr:04x}", ENHANCED, TASK_TIMEOUT) for addr in batch]
            results = await self._run(tasks, deadline)
            for addr, result in zip(batch, results, strict=True):
                routes = (result or {}).get("enhancedRoute")
                if addr == br_rloc and self._enhanced_supported is None:
                    self._enhanced_supported = isinstance(routes, list)
                    if not self._enhanced_supported:
                        return
                if isinstance(routes, list):
                    diagnostics[addr]["enhancedRoute"] = routes

    async def _run(self, tasks: list[dict], deadline: float) -> list[dict | None]:
        assert self.otbr is not None
        try:
            return await self.otbr.run(tasks, deadline)
        except OtbrError as err:
            _LOGGER.debug("Diagnostic tasks failed: %s", err)
            return [None] * len(tasks)
