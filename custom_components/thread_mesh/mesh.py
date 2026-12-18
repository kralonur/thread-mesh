"""Merge OTBR diagnostics and Matter neighbor tables into one Thread link graph.

Everything here is pure data handling so it can be tested without Home Assistant.
Nodes are keyed by their 64-bit extended address as a lowercase hex string.
"""

from dataclasses import dataclass, field
from typing import Any

MATTER_ROLES = {1: "detached", 2: "sleepy", 3: "end_device", 4: "reed", 5: "router", 6: "leader"}


def router_id(rloc16: int) -> int:
    return rloc16 >> 10


def is_router_rloc(rloc16: int) -> bool:
    return rloc16 & 0x1FF == 0


def parse_rloc(value: Any) -> int | None:
    if isinstance(value, int) and 0 <= value <= 0xFFFF:
        return value
    if isinstance(value, str):
        try:
            number = int(value, 16)
        except ValueError:
            return None
        return number if 0 <= number <= 0xFFFF else None
    return None


def _rssi(value: Any) -> int | None:
    return value if type(value) is int and -128 <= value < 0 else None


def _lq(value: Any) -> int | None:
    return value if type(value) is int and 0 <= value <= 3 else None


def _percent(value: Any, scale: float) -> float | None:
    if type(value) in (int, float) and 0 <= value * scale <= 100:
        return round(value * scale, 1)
    return None


@dataclass
class Side:
    """What one end of a link measures about the other end."""

    rssi: int | None = None
    lq: int | None = None
    error_rate: float | None = None
    source: str = ""

    def merge(self, other: "Side") -> None:
        """Fill gaps; an OTBR reading wins over a Matter reading for the same value."""
        for name in ("rssi", "lq", "error_rate"):
            if getattr(self, name) is None:
                setattr(self, name, getattr(other, name))
        if other.source and other.source not in self.source.split("+"):
            self.source = f"{self.source}+{other.source}" if self.source else other.source


@dataclass
class Node:
    ext: str
    role: str = "unknown"
    rloc16: int | None = None
    name: str | None = None
    vendor: str | None = None
    parent: str | None = None
    child_count: int | None = None
    device_id: str | None = None
    matter_status: str | None = None
    otbr_status: str | None = None
    border_router: bool = False
    # Destination router ID -> advertised cost, local two-way LQ and optional relay.
    routes: dict[int, dict[str, int]] = field(default_factory=dict)

    @property
    def router_id(self) -> int | None:
        if self.rloc16 is not None and is_router_rloc(self.rloc16):
            return router_id(self.rloc16)
        return None


@dataclass
class Link:
    a: str
    b: str
    child: bool = False
    sides: dict[str, Side] = field(default_factory=dict)


@dataclass
class MatterInfo:
    """One Matter node with a Thread interface, as known to Home Assistant."""

    ext: str
    name: str
    device_id: str | None
    rloc16: int | None
    role: str | None
    neighbors: list[dict] | None
    status: str
    routes: list[dict] | None = None


class Mesh:
    """Accumulate observations, then build a merged graph."""

    def __init__(self) -> None:
        self.nodes: dict[str, Node] = {}
        self.links: dict[frozenset[str], Link] = {}
        # Router entries we know only by id until something maps them to an address.
        self._router_ext: dict[int, str] = {}
        self._route_lq: list[tuple[str, int, int | None, int | None]] = []
        self._child_lq: list[tuple[str, int, int | None]] = []

    def node(self, ext: str) -> Node:
        if ext not in self.nodes:
            self.nodes[ext] = Node(ext)
        return self.nodes[ext]

    def _set_rloc(self, node: Node, rloc16: int | None) -> None:
        if rloc16 is None:
            return
        node.rloc16 = rloc16
        if is_router_rloc(rloc16):
            self._router_ext[router_id(rloc16)] = node.ext
            if node.role in ("unknown", "child", "sleepy", "end_device"):
                node.role = "router"

    def _side(self, observer: str, peer: str, side: Side, child: bool) -> None:
        key = frozenset((observer, peer))
        link = self.links.get(key)
        if link is None:
            link = self.links[key] = Link(observer, peer, child)
        link.child = link.child or child
        if observer in link.sides:
            link.sides[observer].merge(side)
        else:
            link.sides[observer] = side

    def add_otbr(
        self, diag: dict, *, border_router: bool, leader_router_id: int | None
    ) -> str | None:
        """Add one getNetworkDiagnosticTask result. Returns the node's address."""
        ext = str(diag.get("extAddress") or "").lower()
        if len(ext) != 16:
            return None
        node = self.node(ext)
        node.otbr_status = "ok"
        node.border_router = node.border_router or border_router
        self._set_rloc(node, parse_rloc(diag.get("rloc16")))
        if node.router_id is not None and node.router_id == leader_router_id:
            node.role = "leader"
        vendor = " ".join(v for v in (diag.get("vendorName"), diag.get("vendorModel")) if v)
        node.vendor = vendor or node.vendor

        for child in diag.get("children") or ():
            cext = str(child.get("extAddress") or "").lower()
            if len(cext) != 16:
                continue
            cnode = self.node(cext)
            self._set_rloc(cnode, parse_rloc(child.get("rloc16")))
            if cnode.role == "unknown":
                cnode.role = "end_device" if child.get("rxOnWhenIdle") else "sleepy"
            cnode.parent = ext
            side = Side(
                _rssi(child.get("averageRssi")),
                None,
                _percent(child.get("frameErrorRate"), 100),
                "otbr",
            )
            self._side(ext, cext, side, child=True)

        for neighbor in diag.get("routerNeighbors") or ():
            next_ext = str(neighbor.get("extAddress") or "").lower()
            if len(next_ext) != 16:
                continue
            self._set_rloc(self.node(next_ext), parse_rloc(neighbor.get("rloc16")))
            side = Side(
                _rssi(neighbor.get("averageRssi")),
                None,
                _percent(neighbor.get("frameErrorRate"), 100),
                "otbr",
            )
            self._side(ext, next_ext, side, child=False)

        own_id = node.router_id
        basic = (diag.get("route") or {}).get("routeData") or ()
        for route in [*basic, *(diag.get("enhancedRoute") or ())]:
            if not isinstance(route, dict) or route.get("isSelf"):
                continue
            rid = route.get("routeId")
            if type(rid) is not int or not 0 <= rid < 63 or rid == own_id:
                continue
            entry = node.routes.setdefault(rid, {})
            # Enhanced Route's next hop is an alternate when a direct link exists.
            # Its cost excludes the first hop, unlike the basic Route total.
            if type(direct := route.get("hasLink")) is bool:
                entry["direct"] = direct
                hop = route.get("nextHop")
                if type(hop) is int and 0 <= hop < 63 and hop not in (rid, own_id):
                    entry["next_hop"] = hop
                    onward = route.get("nextHopCost")
                    if type(onward) is int and 0 < onward <= 127:
                        entry["next_cost"] = onward
                if not direct:
                    entry["lq"] = 0
                    continue
            lq_in = _lq(route.get("linkQualityIn"))
            lq_out = _lq(route.get("linkQualityOut"))
            cost = route.get("routeCost")
            if type(cost) is int and 0 <= cost <= 127:
                entry["cost"] = cost  # Zero means unreachable, not free.
            if lq_in is not None and lq_out is not None:
                entry["lq"] = min(lq_in, lq_out)
            if lq_in:
                self._route_lq.append((ext, rid, lq_in, lq_out))

        table = diag.get("childTable")
        if isinstance(table, list):
            node.child_count = len(table)
            for child in table:
                if type(child.get("childId")) is int:
                    self._child_lq.append((ext, child["childId"], _lq(child.get("linkQuality"))))
        return ext

    def add_matter(self, info: MatterInfo) -> None:
        node = self.node(info.ext)
        node.name = info.name
        node.device_id = info.device_id
        node.matter_status = info.status
        if info.role and (node.role == "unknown" or info.status == "ok"):
            if not (node.role == "leader" and info.role == "router"):
                node.role = info.role
        if node.rloc16 is None:
            self._set_rloc(node, info.rloc16)
        # Matter RouteTable.NextHop can be an alternate even on a direct link.
        # PathCost excludes the first hop, unlike the Thread Route TLV's total.
        for route in info.routes or ():
            if not isinstance(route, dict) or route.get("8") is not True:
                continue
            rid, via = route.get("2"), route.get("3")
            if type(rid) is not int or not 0 <= rid < 63 or rid == node.router_id:
                continue
            entry = node.routes.setdefault(rid, {})
            if type(via) is int and 0 <= via < 63 and via not in (rid, node.router_id):
                entry["via"] = via
            lq_in, lq_out = _lq(route.get("5")), _lq(route.get("6"))
            if route.get("9") is True and lq_in is not None and lq_out is not None:
                entry.setdefault("lq", min(lq_in, lq_out))
        child_role = info.role in ("sleepy", "end_device", "reed")
        for entry in info.neighbors or ():
            address = entry.get("0")
            if type(address) is not int or not 0 <= address < 1 << 64:
                continue
            peer = f"{address:016x}"
            if peer == info.ext:
                continue
            pnode = self.node(peer)
            self._set_rloc(pnode, parse_rloc(entry.get("2")))
            is_child = bool(entry.get("13"))
            if is_child:
                pnode.parent = info.ext
                if pnode.role == "unknown":
                    pnode.role = "end_device" if entry.get("10") else "sleepy"
            elif child_role:
                node.parent = peer
            rssi = _rssi(entry.get("6"))
            if rssi is None:
                rssi = _rssi(entry.get("7"))
            side = Side(rssi, _lq(entry.get("5")), _percent(entry.get("8"), 1), "matter")
            self._side(info.ext, peer, side, child=is_child or child_role)

    def build(self) -> tuple[dict[str, Node], list[Link]]:
        """Resolve router ids and child ids collected from route and child tables."""
        # A router's own inbound value beats its neighbor's outbound estimate of it.
        resolved = [(o, self._router_ext.get(r), i, out) for o, r, i, out in self._route_lq]
        for observer, peer, lq_in, _ in resolved:
            if peer:
                self._side(observer, peer, Side(lq=lq_in, source="otbr"), child=False)
        for observer, peer, _, lq_out in resolved:
            if peer:
                self._side(peer, observer, Side(lq=lq_out, source="otbr"), child=False)
        for parent, child_id, lq in self._child_lq:
            pnode = self.nodes[parent]
            if pnode.rloc16 is None:
                continue
            rloc = pnode.rloc16 | child_id
            child = next((n for n in self.nodes.values() if n.rloc16 == rloc), None)
            if child is None:
                continue
            child.parent = parent
            self._side(parent, child.ext, Side(lq=lq, source="otbr"), child=True)
        # A child's parent follows its current RLOC16 when we have one.
        for node in self.nodes.values():
            if node.rloc16 is not None and not is_router_rloc(node.rloc16):
                parent = self._router_ext.get(router_id(node.rloc16))
                if parent:
                    node.parent = parent
                    if node.role == "unknown":
                        node.role = "end_device"
        return self.nodes, list(self.links.values())


def display_name(node: Node) -> str:
    if node.name:
        return node.name
    if node.border_router:
        return "Border router"
    if node.vendor:
        return f"{node.vendor} {node.ext[-4:]}"
    return f"Thread {node.ext[-4:]}"


def weakest(link: Link) -> int | None:
    values = [s.rssi for s in link.sides.values() if s.rssi is not None]
    return min(values) if values else None


def serialize(nodes: dict[str, Node], links: list[Link]) -> dict:
    """The compact structure the card reads from the network sensor."""
    out_nodes = []
    for node in sorted(nodes.values(), key=lambda n: (n.parent is not None, display_name(n))):
        out_nodes.append(
            {
                "id": node.ext,
                "name": display_name(node),
                "role": node.role,
                "border_router": node.border_router,
                "rloc16": None if node.rloc16 is None else f"0x{node.rloc16:04x}",
                "router_id": node.router_id,
                "routes": {str(rid): route for rid, route in node.routes.items()},
                "parent": node.parent,
                "children": node.child_count,
                "vendor": node.vendor,
                "matter": node.matter_status,
                "otbr": node.otbr_status,
                "device_id": node.device_id,
            }
        )
    out_links = []
    for link in links:
        a_side = link.sides.get(link.a, Side())
        b_side = link.sides.get(link.b, Side())
        out_links.append(
            {
                "a": link.a,
                "b": link.b,
                "child": link.child,
                "a_rssi": a_side.rssi,
                "b_rssi": b_side.rssi,
                "a_lq": a_side.lq,
                "b_lq": b_side.lq,
                "a_err": a_side.error_rate,
                "b_err": b_side.error_rate,
            }
        )
    return {"nodes": out_nodes, "links": out_links}
