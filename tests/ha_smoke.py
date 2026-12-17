"""Run the integration inside Home Assistant Core against a fake OTBR REST server."""

import asyncio
import sys
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from aiohttp import web
from homeassistant import bootstrap, loader
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

sys.path.insert(0, str(Path(__file__).parent))
from test_mesh import BR_DIAG, R2_BASIC  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def fake_otbr() -> web.Application:
    actions: dict[str, dict] = {}
    diags: dict[str, dict] = {}
    answers = {"0xe800": BR_DIAG, "0xb400": R2_BASIC}  # 0x5c00 and 0xc400 never answer
    app = web.Application()

    async def node(_):
        return web.json_response(
            {
                "data": {
                    "attributes": {
                        **BR_DIAG,
                        "networkName": "test-net",
                        "leaderData": {"leaderRouterId": 58},
                    }
                }
            }
        )

    async def post(request):
        assert request.content_type == "application/vnd.api+json"
        out = []
        for task in (await request.json())["data"]:
            action_id = f"a{len(actions)}"
            attrs = task["attributes"]
            answer = answers.get(attrs["destination"])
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
        return web.json_response({"data": {"attributes": diags[request.match_info["id"]]}})

    async def delete(request):
        actions.pop(request.match_info["id"], None)
        diags.pop(request.match_info["id"], None)
        return web.Response(status=204)

    app.router.add_get("/api/node", node)
    app.router.add_post("/api/actions", post)
    app.router.add_get("/api/actions/{id}", get_action)
    app.router.add_delete("/api/actions/{id}", delete)
    app.router.add_get("/api/diagnostics/{id}", get_diag)
    app.router.add_delete("/api/diagnostics/{id}", delete)
    app.state = {"actions": actions, "diags": diags}
    return app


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
        result = await hass.config_entries.flow.async_init(
            "thread_mesh", context={"source": "user"}
        )
        assert result["type"] == "form", result
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "url": f"http://127.0.0.1:{port}/",
                "interval": 5,
                "matter": False,
                "link_sensors": True,
            },
        )
        assert result["type"] == "create_entry", result
        assert result["title"] == "test-net"
        await hass.async_block_till_done()

        states = {s.entity_id: s for s in hass.states.async_all("sensor")}
        network = next(s for s in states.values() if "nodes" in s.attributes)
        assert network.state == "6", network.state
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
        assert app.state["actions"] == {} and app.state["diags"] == {}, "tasks not cleaned up"
        print("smoke ok:", network.state, child.state, heard.entity_id, heard.state)
        await hass.async_stop(force=True)
    await runner.cleanup()


asyncio.run(main())
