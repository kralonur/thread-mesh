"""Run the integration inside Home Assistant Core against a fake OTBR REST server."""

import asyncio
import base64
import json
import sys
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from homeassistant import bootstrap, loader
from homeassistant.components import frontend, lovelace
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

sys.path.insert(0, str(Path(__file__).parent))
from test_mesh import BR, BR_DIAG, C1, C2, R1, R2_BASIC, R3  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def fake_otbr() -> web.Application:
    actions: dict[str, dict] = {}
    diags: dict[str, dict] = {}
    answers = {"0xe800": BR_DIAG, "0xb400": R2_BASIC}  # 0x5c00 and 0xc400 never answer
    app = web.Application()

    live = {
        **BR_DIAG,
        "networkName": "test-net",
        "extPanId": "aabbccddeeff1234",
        "state": "leader",
        "leaderData": {"leaderRouterId": 58},
    }

    async def live_node(_):
        if not app.state["live"]:
            raise web.HTTPNotFound()
        return web.json_response(live)

    async def node(_):
        # Some builds leave the JSON:API node frozen at its pre-attachment address.
        cached = (
            {**live, "state": "disabled", "rloc16": "0x0000", "leaderData": {"leaderRouterId": 0}}
            if app.state["live"]
            else live
        )
        return web.json_response({"data": {"attributes": cached}})

    async def collection(_):
        if app.state["collection"] == "missing":
            raise web.HTTPNotFound()
        if app.state["collection"] == "invalid":
            return web.json_response({"data": {}})
        if app.state["collection"] == "unreachable":
            raise web.HTTPServiceUnavailable()
        return web.json_response({"data": list(actions.values())})

    async def post(request):
        assert request.content_type == "application/vnd.api+json"
        out = []
        tasks = (await request.json())["data"]
        for task in tasks:
            attrs = task["attributes"]
            types = attrs["types"]
            if "enhancedRoute" in types:
                app.state["probes"].append(attrs["destination"])
                if not app.state["enhanced"]:
                    raise web.HTTPBadRequest()
            if app.state["split"] and "route" in types and "children" in types:
                raise web.HTTPBadRequest()
        for task in tasks:
            action_id = f"a{len(actions)}"
            attrs = task["attributes"]
            answer = answers.get(attrs["destination"])
            if app.state["retry_only"] and attrs["destination"] == "0xb400":
                if (
                    "route" not in attrs["types"]
                    or "children" not in attrs["types"]
                    or "vendorName" in attrs["types"]
                ):
                    answer = None
                else:
                    app.state["retries"].append(attrs["destination"])
            item = {
                "id": action_id,
                "type": task["type"],
                "attributes": {**attrs, "status": "completed" if answer else "stopped"},
            }
            if answer:
                diags[f"d{action_id}"] = {
                    k: v for k, v in answer.items() if k in attrs["types"] or k == "extAddress"
                }
                item["relationships"] = {
                    "result": {"data": {"type": "diagnostics", "id": f"d{action_id}"}}
                }
            actions[action_id] = item
            out.append(item)
        return web.json_response({"data": out})

    async def get_action(request):
        return web.json_response({"data": actions[request.match_info["id"]]})

    async def get_diag(request):
        diag = diags[request.match_info["id"]]
        if app.state["drop_result"] and diag.get("extAddress") == R1 and "children" in diag:
            raise web.HTTPServiceUnavailable()
        return web.json_response({"data": {"attributes": diag}})

    async def delete(request):
        actions.pop(request.match_info["id"], None)
        diags.pop(request.match_info["id"], None)
        return web.Response(status=204)

    app.router.add_get("/node", live_node)
    app.router.add_get("/api/node", node)
    app.router.add_get("/api/actions", collection)
    app.router.add_post("/api/actions", post)
    app.router.add_get("/api/actions/{id}", get_action)
    app.router.add_delete("/api/actions/{id}", delete)
    app.router.add_get("/api/diagnostics/{id}", get_diag)
    app.router.add_delete("/api/diagnostics/{id}", delete)
    app.state = {
        "actions": actions,
        "diags": diags,
        "answers": answers,
        "collection": "missing",
        "live": False,
        "retry_only": False,
        "retries": [],
        "probes": [],
        "enhanced": False,
        "split": True,
        "drop_result": False,
    }
    return app


def matter_node(node_id, address, pan, rloc=0xE803):
    attrs = {
        "0/51/0": [{"7": 4, "4": base64.b64encode(bytes.fromhex(address)).decode()}],
        "0/53/1": 2,
        "0/53/2": "same-name",
        "0/53/4": pan,
        "0/53/64": rloc,
    }
    return Mock(node_id=node_id, available=True, node_data=Mock(attributes=attrs))


async def check_dashboard(hass, path, entry):
    """Check the sidebar and the actual saved Lovelace configuration."""
    dashboard = hass.data[lovelace.LOVELACE_DATA].dashboards[path]
    assert frontend.async_panel_exists(hass, path)
    assert dashboard.config["show_in_sidebar"] and dashboard.config["icon"] == "mdi:graph-outline"
    assert dashboard.mode == "storage"
    config = await dashboard.async_load(False)
    [view] = config["views"]
    assert view["type"] == "panel"
    [card] = view["cards"]
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", "thread_mesh", f"{entry.unique_id}_network"
    )
    assert entity_id and card == {
        "type": "custom:thread-mesh-diagnostics-card",
        "entity": entity_id,
    }
    return dashboard


async def check_matter(hass, url):
    """Two fabrics and same-named networks with overlapping short addresses."""
    from custom_components.thread_mesh.diagnostics import async_get_config_entry_diagnostics

    pan = 0xAABBCCDDEEFF1234
    unrelated = matter_node(1, "0123456789abcdef", 7)
    no_id = matter_node(2, "123456789abcdef0", None)
    button = matter_node(3, C1, pan)
    other = matter_node(4, C2, pan, 0xE801)
    neighbor = {"0": int(BR, 16), "2": 0xE800, "5": 3, "6": -68, "13": False}

    def fabric(identifier, nodes, value):
        client = Mock(server_info=Mock(compressed_fabric_id=identifier))
        client.get_nodes.return_value = nodes
        client.read_attribute = AsyncMock(return_value={"0/53/4": value, "0/53/7": [neighbor]})
        entry = Mock(entry_id=str(identifier))
        entry.runtime_data.adapter.matter_client = client
        return entry, client

    first, foreign = fabric(1, [unrelated, no_id], 7)
    second, client = fabric(2, [button, other], pan)
    loaded = hass.config_entries.async_loaded_entries
    entries = hass.config_entries.async_entries
    routers = []

    def get_loaded(domain=None, **kwargs):
        if domain == "matter":
            return [first, second]
        return loaded(domain, **kwargs)

    def configured(domain=None, *args, **kwargs):
        if domain == "otbr":
            return routers
        return entries(domain, *args, **kwargs)

    async def create(source, **options):
        flow = hass.config_entries.flow
        result = await flow.async_init("thread_mesh", context={"source": "user"})
        assert result["step_id"] == "user", result
        result = await flow.async_configure(result["flow_id"], {"source": source})
        assert result["step_id"] == "setup", result
        fields = {str(key) for key in result["data_schema"].schema}
        if source.startswith("matter:"):
            assert fields == {"interval", "link_sensors", "create_dashboard"}
        else:
            assert "url" in fields
        result = await flow.async_configure(
            result["flow_id"], {"interval": 10, "link_sensors": False, **options}
        )
        await hass.async_block_till_done()
        return result

    with (
        patch.object(type(hass.config_entries), "async_loaded_entries", side_effect=get_loaded),
        patch.object(type(hass.config_entries), "async_entries", side_effect=configured),
    ):
        source = f"matter:{pan:016x}"
        result = await create(source, create_dashboard=False)
        assert result["type"] == "create_entry", result
        entry = result["result"]
        assert "url" not in entry.data
        # Opting out leaves existing dashboards alone. Configure adds one later
        # without changing polling options or starting another Matter scan.
        dashboards = hass.data[lovelace.LOVELACE_DATA].dashboards
        assert "thread-mesh-2" not in dashboards
        options = hass.config_entries.options
        opt = await options.async_init(entry.entry_id)
        fields = {str(key): key for key in opt["data_schema"].schema}
        assert set(fields) == {"interval", "link_sensors", "create_dashboard"}
        assert fields["create_dashboard"].default() is False
        # A failed save should not leave an empty panel or prevent a retry.
        with (
            patch.object(lovelace.dashboard.LovelaceStorage, "async_save", side_effect=OSError),
            patch("custom_components.thread_mesh.dashboard._LOGGER.exception") as logged,
        ):
            failed = await options.async_configure(opt["flow_id"], {"create_dashboard": True})
            assert failed["errors"] == {"base": "dashboard_failed"}
            logged.assert_called_once()
        assert "thread-mesh-2" not in dashboards
        assert not frontend.async_panel_exists(hass, "thread-mesh-2")
        result = await options.async_configure(opt["flow_id"], {"create_dashboard": True})
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
        assert "create_dashboard" not in entry.options
        await check_dashboard(hass, "thread-mesh-2", entry)
        opt = await options.async_init(entry.entry_id)
        assert "create_dashboard" not in opt["data_schema"].schema
        options.async_abort(opt["flow_id"])
        assert not foreign.read_attribute.called
        assert client.read_attribute.await_count == 2
        coord = entry.runtime_data
        data = coord.data
        assert data.scan["status"] == "ok" and data.scan["source"] == "matter"
        assert data.scan["expected"] == data.scan["responded"] == 2
        assert data.border_router is None and not any(n.border_router for n in data.nodes.values())
        assert set(data.nodes) == {C1, C2, BR} and len(data.links) == 2
        assert data.nodes[C1].parent == BR
        assert data.links[0].sides[C1].rssi == -68
        assert (await create(source))["reason"] == "already_configured"
        report = await async_get_config_entry_diagnostics(hass, entry)
        assert f"{pan:016x}" not in json.dumps(report)
        assert "same-name" not in json.dumps(report)

        # A second independent entry must not read the first network.
        call_count = client.read_attribute.await_count
        foreign.read_attribute.return_value = {"0/53/4": 7, "0/53/7": []}
        separate = (await create("matter:0000000000000007"))["result"]
        await check_dashboard(hass, "thread-mesh-3", separate)
        await check_dashboard(hass, "thread-mesh-2", entry)
        assert set(separate.runtime_data.data.nodes) == {"0123456789abcdef"}
        assert client.read_attribute.await_count == call_count
        assert foreign.read_attribute.await_count == 1
        await hass.config_entries.async_remove(separate.entry_id)

        last = data.updated
        other.available = False
        await coord.async_refresh()
        assert coord.data.scan["status"] == "partial"
        assert coord.data.scan["last_success"] == last
        button.available = False
        await coord.async_refresh()
        assert coord.data.scan["status"] == "failed"
        assert coord.data.scan["last_success"] == last
        button.available = other.available = True
        client.read_attribute.return_value = {"0/53/4": 7, "0/53/7": [neighbor]}
        await coord.async_refresh()
        assert not coord.data.nodes, "must drop devices that moved to another network"
        client.read_attribute.return_value = {"0/53/4": pan, "0/53/7": [neighbor]}
        await coord.async_refresh()
        assert coord.data.scan["status"] == "ok" and len(coord.history["samples"]) == 2
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()

        # Eight fully connected routers, each with seven children. Read both
        # sides of all 84 links, then lose and recover one of the 64 devices.
        fleet = [
            matter_node(i, f"{i:016x}", pan, ((i - 1) % 8 + 1) << 10 | (i - 1) // 8)
            for i in range(1, 65)
        ]
        for router in fleet[:8]:
            router.node_data.attributes["0/53/1"] = 5
        client.get_nodes.return_value = fleet
        active = peak = 0

        async def table(node_id, paths):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            active -= 1
            parent = (node_id - 1) % 8 + 1
            peers = (
                [i for i in range(1, 9) if i != node_id] + list(range(node_id + 8, 65, 8))
                if node_id <= 8
                else [parent]
            )
            return {
                "0/53/4": pan,
                "0/53/7": [
                    {
                        "0": i,
                        "2": fleet[i - 1].node_data.attributes["0/53/64"],
                        "5": 3,
                        "6": -61,
                        "13": i > 8,
                    }
                    for i in peers
                ],
            }

        client.read_attribute.side_effect = table
        # Reinstalling the same network should recognize its existing card.
        large = (await create(source, link_sensors=True))["result"]
        await check_dashboard(hass, "thread-mesh-2", large)
        assert "thread-mesh-4" not in dashboards
        coord = large.runtime_data
        assert 1 < peak <= 6
        assert coord.data.scan["responded"] == 64 and len(coord.data.links) == 84
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "sensor", "thread_mesh", f"{large.unique_id}_network"
        )
        state = hass.states.get(entity_id)
        assert state.state == "64" and len(state.attributes["links"]) == 84
        sensors = er.async_entries_for_config_entry(registry, large.entry_id)
        assert len(sensors) == 1 + 64 + 168
        assert sum(hass.states.get(s.entity_id).state == "-61" for s in sensors) == 232
        latest = coord.data.updated
        fleet[-1].available = False
        await coord.async_refresh()
        assert coord.data.scan["status"] == "partial" and coord.data.scan["responded"] == 63
        assert coord.data.scan["last_success"] == latest
        fleet[-1].available = True
        await coord.async_refresh()
        assert list(hass.states.get(entity_id).attributes["snapshots"]) == [latest]
        assert not coord.data.scan["changes"]
        await hass.config_entries.async_remove(large.entry_id)
        await hass.async_block_till_done()
        client.get_nodes.return_value = [button, other]
        client.read_attribute.side_effect = None

        routers.append(Mock(entry_id="detected", data={"url": url}, title="OTBR", disabled_by=None))
        combined = (await create("detected", matter=True))["result"]
        coord = combined.runtime_data
        assert coord.data.scan["source"] == "combined"
        assert coord.data.scan["matter_responded"] == 2
        assert coord.data.nodes[C1].matter_status == "ok"
        assert coord.data.nodes[BR].border_router
        assert (await create(source))["reason"] == "already_configured"
        with patch.object(
            coord.otbr, "node", return_value={"extAddress": BR, "extPanId": "0000000000000007"}
        ):
            await coord.async_refresh()
        assert coord.data.scan["otbr_unavailable"] and coord.data.scan["status"] == "partial"
        assert coord.data.border_router is None and set(coord.data.nodes) == {BR, C1, C2}
        report = await async_get_config_entry_diagnostics(hass, combined)
        assert report["scan"]["otbr_unavailable"] is True
        assert report["scan"]["matter_responded"] == report["scan"]["matter_expected"] == 2
        assert not any(key in json.dumps(report) for key in ("same-name", str(pan), C1, BR, url))
        assert foreign.read_attribute.await_count == 1
        await hass.config_entries.async_remove(combined.entry_id)
        await hass.async_block_till_done()


async def main() -> None:
    app = fake_otbr()
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    with TemporaryDirectory() as config:
        copytree(ROOT / "custom_components", Path(config) / "custom_components")
        hass = HomeAssistant(config)
        loader.async_setup(hass)
        hass.config.skip_pip = True
        assert await bootstrap.async_from_config_dict({"frontend": {}}, hass)
        await hass.async_start()
        # Manual setup remains usable if Core no longer exposes its collection.
        with patch.dict(hass.data["websocket_api"], {"lovelace/dashboards/list": None}):
            flow = hass.config_entries.flow
            manual = await flow.async_init("thread_mesh", context={"source": "user"})
            assert "create_dashboard" not in manual["data_schema"].schema
            flow.async_abort(manual["flow_id"])

        result = await hass.config_entries.flow.async_init(
            "thread_mesh", context={"source": "user"}
        )
        assert result["type"] == "form", result
        fields = {str(key): key for key in result["data_schema"].schema}
        assert fields["create_dashboard"].default() is True
        settings = {
            "url": f"http://127.0.0.1:{port}/",
            "interval": 5,
            "matter": False,
            "link_sensors": True,
        }
        for mode, error in (
            ("missing", "unsupported_actions"),
            ("invalid", "unsupported_actions"),
            ("unreachable", "cannot_connect"),
        ):
            app.state["collection"] = mode
            result = await hass.config_entries.flow.async_configure(result["flow_id"], settings)
            assert result["type"] == "form" and result["errors"] == {"base": error}, result
        app.state["collection"] = "ok"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], settings)
        assert result["type"] == "create_entry", result
        assert result["title"] == "test-net" and result["description"] == "dashboard"
        await hass.async_block_till_done()

        states = {s.entity_id: s for s in hass.states.async_all("sensor")}
        network = next(s for s in states.values() if "nodes" in s.attributes)
        assert network.state == "6", network.state
        dashboard = await check_dashboard(hass, "thread-mesh", result["result"])
        assert dashboard.config["title"] == "Thread Mesh"
        custom = {"views": [{"title": "Keep this view", "cards": []}]}
        await dashboard.async_save(custom)
        manifest = ROOT / "custom_components/thread_mesh/manifest.json"
        assert (
            network.attributes["integration_version"] == json.loads(manifest.read_text())["version"]
        )
        assert network.attributes["scan"] == {
            "changes": [],
            "source": "otbr",
            "expected": 4,
            "responded": 2,
            "extended": 1,
            "status": "partial",
            "last_success": None,
        }, network.attributes["scan"]
        assert app.state["probes"] == ["0xe800"]
        assert len(network.attributes["links"]) >= 5
        border = next(n for n in network.attributes["nodes"] if n["border_router"])
        assert border["routes"]["49"] == {"cost": 2, "lq": 2}
        registry = er.async_get(hass)
        signals = [e for e in registry.entities.values() if e.unique_id.endswith("_signal")]
        assert len(signals) == 5, [e.unique_id for e in signals]
        child = states[
            registry.async_get_entity_id("sensor", "thread_mesh", "0200000000000021_signal")
        ]
        assert child.state == "-71", child.state
        links = [e for e in registry.entities.values() if e.unique_id.endswith("_rssi")]
        assert len(links) == 5, [e.unique_id for e in links]
        heard = states[
            registry.async_get_entity_id(
                "sensor", "thread_mesh", "0200000000000005_8200000000000013_rssi"
            )
        ]
        assert heard.state == "-90", heard.state
        assert heard.attributes["link_quality"] == 2, heard.attributes
        entry = result["result"]

        async def refresh():
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            assert not app.state["actions"] and not app.state["diags"], "tasks not cleaned up"
            return hass.states.get(network.entity_id)

        changes_seen = []
        alerts_seen = []
        hass.bus.async_listen("thread_mesh_change", changes_seen.append)
        hass.bus.async_listen("thread_mesh_alert", alerts_seen.append)
        answers = app.state["answers"]
        # Initial setup used the /api/node fallback. Prefer live state when available.
        app.state["live"] = True
        app.state["split"] = False
        answers.update(
            {
                "0x5c00": {**R2_BASIC, "extAddress": R1, "rloc16": "0x5c00", "children": []},
                "0xc400": {**R2_BASIC, "extAddress": R3, "rloc16": "0xc400", "routerNeighbors": []},
            }
        )
        partial = await refresh()
        assert partial.state == "6", "the cached RLOC must not override the live border router"
        assert any(
            n["role"] == "leader" and n["border_router"] for n in partial.attributes["nodes"]
        )
        assert partial.attributes["scan"] == {
            "source": "otbr",
            "expected": 4,
            "responded": 4,
            "extended": 3,
            "status": "partial",
            "last_success": None,
            "changes": [],
        }
        answers["0xb400"] = {**R2_BASIC, "children": []}
        app.state["retry_only"] = True
        full = await refresh()
        assert app.state["retries"] == ["0xb400"], "retry the missing router without vendor fields"
        app.state["retry_only"] = False
        success = full.attributes["updated"]
        assert full.attributes["scan"] == {
            "changes": [],
            "source": "otbr",
            "expected": 4,
            "responded": 4,
            "extended": 4,
            "status": "ok",
            "last_success": success,
        }
        assert app.state["probes"] == ["0xe800"], "unsupported type should not be retried"
        # A failed result fetch must not discard the other routers in the batch.
        app.state["drop_result"] = True
        partial = await refresh()
        assert partial.attributes["scan"] == {
            "source": "otbr",
            "expected": 4,
            "responded": 4,
            "extended": 3,
            "status": "partial",
            "last_success": success,
            "changes": [],
        }
        assert not changes_seen and not alerts_seen
        app.state["drop_result"] = False
        children = [dict(child) for child in BR_DIAG["children"]]
        children[0]["averageRssi"] = -89
        answers["0xe800"] = {**BR_DIAG, "children": children}
        weak = await refresh()
        assert weak.attributes["snapshots"] == [success]
        assert weak.attributes["findings"][0]["kind"] == "signal_drop"
        assert len(alerts_seen) == 1 and alerts_seen[0].data["entry_id"] == entry.entry_id
        weak = await refresh()
        assert len(alerts_seen) == 1
        success = weak.attributes["updated"]
        answers.clear()
        failed = await refresh()
        assert failed.state == "unknown", failed
        assert failed.attributes["scan"] == {
            "changes": [],
            "source": "otbr",
            "expected": None,
            "responded": 0,
            "extended": 0,
            "status": "failed",
            "last_success": success,
        }

        assert failed.attributes["findings"] == []
        assert not changes_seen
        answers["0xe800"] = {**BR_DIAG, "route": {"routeData": []}, "children": []}
        recovered = await refresh()
        changes = recovered.attributes["scan"]["changes"]
        assert len(changes) == 2 and all(c["kind"] == "missing" for c in changes), changes

        assert len(changes_seen) == 2
        assert all(event.data["kind"] == "missing" for event in changes_seen)

        # A reload reprobes the optional TLV, first locally, then only on responding routers.
        app.state["enhanced"] = True
        app.state["probes"].clear()
        answers["0xe800"] = {**BR_DIAG, "enhancedRoute": [{"routeId": 49, "hasLink": True}]}
        answers["0xb400"] = R2_BASIC
        # 0.7 entries have a URL but no saved extended PAN ID.
        hass.config_entries.async_update_entry(entry, data={"url": entry.data["url"]})
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert entry.data["extended_pan_id"] == "aabbccddeeff1234"
        await hass.async_block_till_done()
        assert app.state["probes"] == ["0xe800", "0xb400"]
        enhanced = hass.states.get(network.entity_id)
        border = next(n for n in enhanced.attributes["nodes"] if n["border_router"])
        assert border["routes"]["49"]["direct"] is True
        assert not app.state["actions"] and not app.state["diags"], "tasks not cleaned up"
        assert enhanced.attributes["scan"]["changes"] == changes
        assert enhanced.attributes["scan"]["last_success"] == recovered.attributes["updated"]
        assert len(changes_seen) == 2 and len(alerts_seen) == 1

        from custom_components.thread_mesh.diagnostics import async_get_config_entry_diagnostics

        report = await async_get_config_entry_diagnostics(hass, entry)
        assert report["scan"]["status"] == "partial"
        assert report["reported_next_hops"] == 0
        for private in (
            entry.unique_id,
            "test-net",
            R1,
            "127.0.0.1",
            "OrangePi",
            "0200000000000021",
        ):
            assert private not in json.dumps(report)

        command, schema = hass.data["websocket_api"]["thread_mesh/snapshot"]
        connection = Mock()
        msg = schema(
            {
                "id": 1,
                "type": "thread_mesh/snapshot",
                "entity_id": network.entity_id,
                "updated": success,
            }
        )
        connection.user.permissions.check_entity.return_value = False
        command(hass, connection, msg)
        assert connection.send_error.call_args.args[1] == "unauthorized"
        connection.user.permissions.check_entity.return_value = True
        command(hass, connection, {**msg, "entity_id": child.entity_id})
        assert connection.send_error.call_args.args[1] == "not_found"
        connection.send_result.assert_not_called()
        command(hass, connection, msg)
        saved = connection.send_result.call_args.args[1]
        assert saved["updated"] == success and len(saved["nodes"]) == 6
        assert saved["links"] == list(weak.attributes["links"])
        path = Path(config) / ".storage" / f"thread_mesh.{entry.entry_id}"
        assert path.exists()
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
        assert not path.exists()
        assert await dashboard.async_load(False) == custom
        assert not frontend.async_panel_exists(hass, "thread-mesh-2")
        await check_matter(hass, settings["url"])
        assert await dashboard.async_load(False) == custom
        print("smoke ok:", network.state, child.state, heard.entity_id, heard.state)
        await hass.async_stop(force=True)
    await runner.cleanup()


# CI runs with --network none: there is no default multicast interface.
with patch(
    "homeassistant.components.zeroconf._async_get_zc_args",
    return_value={"interfaces": ["127.0.0.1"]},
):
    asyncio.run(main())
