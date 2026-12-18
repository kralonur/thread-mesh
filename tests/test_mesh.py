"""Graph building from OTBR diagnostics shaped like real responses."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "thread_mesh"))

from history import topology_changes  # noqa: E402
from mesh import MatterInfo, Mesh, Node, serialize  # noqa: E402

BR = "0200000000000005"
R1, R2, R3 = "8200000000000011", "8200000000000012", "8200000000000013"
C1, C2 = "0200000000000021", "0200000000000022"

BR_DIAG = {
    "extAddress": BR,
    "rloc16": "0xe800",
    "vendorName": "DIY",
    "vendorModel": "OrangePi-C6",
    "route": {
        "routeData": [
            {"routeId": 23, "linkQualityOut": 3, "linkQualityIn": 3},
            {"routeId": 45, "linkQualityOut": 3, "linkQualityIn": 3},
            {"routeId": 49, "linkQualityOut": 2, "linkQualityIn": 2, "routeCost": 2},
            {"routeId": 58, "linkQualityOut": 0, "linkQualityIn": 0},
        ]
    },
    "childTable": [{"childId": 3, "linkQuality": 3}, {"childId": 1, "linkQuality": 3}],
    "children": [
        {
            "rloc16": "0xe803",
            "extAddress": C1,
            "averageRssi": -71,
            "frameErrorRate": 0.0747,
            "rxOnWhenIdle": False,
        },
        {
            "rloc16": "0xe801",
            "extAddress": C2,
            "averageRssi": -70,
            "frameErrorRate": 0.02,
            "rxOnWhenIdle": False,
        },
    ],
    "routerNeighbors": [
        {"rloc16": "0x5c00", "extAddress": R1, "averageRssi": -76, "frameErrorRate": 0.001},
        {"rloc16": "0xb400", "extAddress": R2, "averageRssi": -79},
        {"rloc16": "0xc400", "extAddress": R3, "averageRssi": -90, "frameErrorRate": 0},
    ],
}

R2_BASIC = {
    "extAddress": R2,
    "rloc16": "0xb400",
    "vendorName": "",
    "route": {
        "routeData": [
            {"routeId": 23, "linkQualityOut": 3, "linkQualityIn": 3},
            {"routeId": 45, "linkQualityOut": 0, "linkQualityIn": 0},
            {"routeId": 58, "linkQualityOut": 3, "linkQualityIn": 2},
        ]
    },
}


class MeshTest(unittest.TestCase):
    def build(self, *matter):
        mesh = Mesh()
        mesh.add_otbr(BR_DIAG, border_router=True, leader_router_id=58)
        mesh.add_otbr(R2_BASIC, border_router=False, leader_router_id=58)
        for info in matter:
            mesh.add_matter(info)
        return mesh.build()

    def link(self, links, a, b):
        return next(link for link in links if {link.a, link.b} == {a, b})

    def test_border_router_children_and_neighbors(self):
        nodes, links = self.build()
        self.assertEqual(nodes[BR].role, "leader")
        self.assertTrue(nodes[BR].border_router)
        self.assertEqual(nodes[BR].vendor, "DIY OrangePi-C6")
        self.assertEqual(nodes[C1].parent, BR)
        self.assertEqual(nodes[C1].role, "sleepy")
        child = self.link(links, BR, C1)
        self.assertTrue(child.child)
        self.assertEqual(child.sides[BR].rssi, -71)
        self.assertEqual(child.sides[BR].error_rate, 7.5)
        self.assertEqual(child.sides[BR].lq, 3)  # from childTable via child id
        self.assertEqual(nodes[R3].router_id, 49)
        self.assertEqual(self.link(links, BR, R3).sides[BR].rssi, -90)

    def test_route_table_fills_link_quality_both_ways(self):
        nodes, links = self.build()
        link = self.link(links, BR, R2)
        self.assertEqual(link.sides[BR].rssi, -79)
        self.assertEqual(link.sides[BR].lq, 3)
        # R2 reports linkQualityIn 2 from the leader (router id 58).
        self.assertEqual(link.sides[R2].lq, 2)
        self.assertIsNone(link.sides[R2].rssi)
        # R2 hears R1 directly (LQ 3); its own route entry (id 45) is not a link.
        self.assertEqual(self.link(links, R2, R1).sides[R2].lq, 3)
        self.assertFalse(any(link.a == link.b for link in links))

    def test_routes_keep_costs_separate_from_matter_relay_hints(self):
        mesh = Mesh()
        mesh.add_otbr(BR_DIAG, border_router=True, leader_router_id=58)
        routes = [
            {"routeId": 58, "linkQualityOut": 2, "linkQualityIn": 3, "routeCost": 2},
            {"routeId": 45, "linkQualityOut": 0, "linkQualityIn": 0, "routeCost": 3},
            {"routeId": 0, "linkQualityOut": 0, "linkQualityIn": 0, "routeCost": 0},
        ]
        mesh.add_otbr(
            {"extAddress": R3, "rloc16": "0xc400", "route": {"routeData": routes}},
            border_router=False,
            leader_router_id=58,
        )
        table = [
            {"2": 58, "3": 23, "4": 1, "5": 3, "6": 3, "8": True, "9": True},
            {"2": 23, "3": 63, "5": 3, "6": 3, "8": True, "9": True},
            {"2": 45, "3": 0, "8": True},
            {"2": 49, "3": 23, "8": True},
            {"2": 42, "3": 23, "8": False},
        ]
        mesh.add_matter(MatterInfo(R3, "Lamp", None, 0xC400, "router", [], "ok", table))
        nodes, links = mesh.build()
        lamp = next(n for n in serialize(nodes, links)["nodes"] if n["id"] == R3)
        self.assertEqual(
            lamp["routes"],
            {
                "58": {"cost": 2, "lq": 2, "via": 23},
                "23": {"lq": 3},
                "45": {"cost": 3, "lq": 0, "via": 0},
                "0": {"cost": 0, "lq": 0},
            },
        )
        self.assertFalse(any({link.a, link.b} == {R3, R2} for link in links))

    def test_enhanced_routes_are_separate_from_total_cost_and_matter_hints(self):
        mesh = Mesh()
        mesh.add_otbr(BR_DIAG, border_router=True, leader_router_id=58)
        enhanced = [
            {"routeId": 58, "isSelf": True},
            {
                "routeId": 49,
                "isSelf": False,
                "hasLink": True,
                "linkQualityIn": 2,
                "linkQualityOut": 3,
                "nextHop": 23,
                "nextHopCost": 1,
            },
            {"routeId": 9, "hasLink": False, "nextHop": 0, "nextHopCost": 2},
            {"routeId": 10, "hasLink": False, "nextHop": 63},
            {"routeId": 11, "hasLink": False, "nextHop": 58},
        ]
        mesh.add_otbr(
            {"extAddress": BR, "enhancedRoute": enhanced},
            border_router=True,
            leader_router_id=58,
        )
        table = [{"2": 49, "3": 45, "8": True}]
        mesh.add_matter(MatterInfo(BR, "Gateway", None, 0xE800, "leader", [], "ok", table))
        nodes, links = mesh.build()
        routes = next(n["routes"] for n in serialize(nodes, links)["nodes"] if n["id"] == BR)
        self.assertNotIn("58", routes)
        self.assertEqual(
            routes["49"],
            {"cost": 2, "lq": 2, "direct": True, "next_hop": 23, "next_cost": 1, "via": 45},
        )
        self.assertEqual(routes["9"], {"direct": False, "lq": 0, "next_hop": 0, "next_cost": 2})
        self.assertNotIn("next_hop", routes["10"])
        self.assertNotIn("next_hop", routes["11"])

    def test_matter_adds_names_and_reverse_rssi(self):
        neighbor = {"0": int(BR, 16), "2": 0xE800, "5": 3, "6": -68, "8": 1, "13": False}
        info = MatterInfo(C1, "Hall sensor", "dev1", 0xE803, "sleepy", [neighbor], "ok")
        nodes, links = self.build(info)
        self.assertEqual(nodes[C1].name, "Hall sensor")
        link = self.link(links, BR, C1)
        self.assertEqual(link.sides[C1].rssi, -68)
        self.assertEqual(link.sides[BR].rssi, -71)
        self.assertEqual(link.sides[C1].source, "matter")

    def test_matter_only_child_without_known_border(self):
        mesh = Mesh()
        neighbor = {"0": int(R2, 16), "2": 0xB400, "5": 3, "6": -72}
        mesh.add_matter(MatterInfo(C1, "Button", None, 0xB401, "reed", [neighbor], "ok"))
        nodes, links = mesh.build()
        self.assertEqual(nodes[C1].parent, R2)
        self.assertFalse(any(n.border_router for n in nodes.values()))
        self.assertTrue(links[0].child)
        self.assertEqual(links[0].sides[C1].rssi, -72)
        self.assertNotIn(R2, links[0].sides)

    def test_offline_matter_node_without_otbr_data(self):
        info = MatterInfo("00000000000000aa", "Valve", None, None, "sleepy", None, "error")
        nodes, _ = self.build(info)
        self.assertEqual(nodes["00000000000000aa"].matter_status, "error")
        self.assertIsNone(nodes["00000000000000aa"].parent)

    def test_child_parent_follows_rloc(self):
        info = MatterInfo("00000000000000bb", "Plug child", None, 0xB401, "end_device", None, "ok")
        nodes, _ = self.build(info)
        self.assertEqual(nodes["00000000000000bb"].parent, R2)

    def test_topology_changes_compare_known_parents_not_renames(self):
        previous, _ = self.build()
        current, _ = self.build()
        current[C1].name = "Lock"
        current[C1].parent = R2
        current[C2].parent = None
        del current[R1]
        current["new"] = Node("new", name="Lamp")
        self.assertCountEqual(
            topology_changes(
                {n["id"]: n for n in serialize(previous, [])["nodes"]},
                {n["id"]: n for n in serialize(current, [])["nodes"]},
            ),
            [
                {
                    "kind": "parent",
                    "id": C1,
                    "name": "Lock",
                    "before": "Border router",
                    "after": "Thread 0012",
                },
                {"kind": "seen", "id": "new", "name": "Lamp"},
                {"kind": "missing", "id": R1, "name": "Thread 0011"},
            ],
        )

    def test_serialize(self):
        nodes, links = self.build()
        data = serialize(nodes, links)
        self.assertEqual(len(data["nodes"]), 6)
        br = next(n for n in data["nodes"] if n["id"] == BR)
        self.assertEqual(br["router_id"], 58)
        self.assertEqual(br["name"], "Border router")
        self.assertTrue(all({"a", "b", "a_rssi", "b_rssi"} <= set(link) for link in data["links"]))


if __name__ == "__main__":
    unittest.main()
