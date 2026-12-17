// Exercise the data and geometry helpers from the same file HA serves, without a DOM.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");

const card = join(__dirname, "../custom_components/thread_mesh/thread-mesh-card.js");
const context = { HTMLElement: class {}, customElements: { get: () => true } };
runInNewContext(readFileSync(card, "utf8"), context);
const { network, layout, edgeLabels, level } = context;

const nodes = [
  { id: "br", role: "leader", router_id: 3, otbr: "ok" },
  { id: "light", role: "router", router_id: 4, matter: "ok", device_id: "lamp" },
];
function graph(links, hass = {}, devices = nodes) {
  return network({ entity_id: "sensor.network", attributes: { nodes: devices, links, border_router: "br" } }, hass);
}

test("directional history follows receiver and peer, even with renamed entities and reordered links", () => {
  const hass = {
    entities: {
      "sensor.network": { entity_id: "sensor.network", device_id: "gateway", platform: "thread_mesh" },
      "sensor.custom": { entity_id: "sensor.custom", device_id: "gateway", platform: "thread_mesh" },
      "sensor.reverse": { entity_id: "sensor.reverse", device_id: "lamp", platform: "thread_mesh" },
    },
    states: {
      "sensor.custom": { attributes: { peer_extended_address: "light" } },
      "sensor.reverse": { attributes: { peer_extended_address: "br" } },
    },
  };
  const first = graph([{ a: "br", b: "light", a_rssi: -91, b_rssi: -65 }], hass).edges[0];
  const next = graph([{ a: "br", b: "other" }, { a: "light", b: "br", b_rssi: -90 }], hass).edges[1];
  assert.equal(first.signal, -91);
  assert.equal(first.a_sensor, "sensor.custom");
  assert.equal(next.key, first.key);
  assert.equal(next.a_sensor, "sensor.reverse");
  assert.equal(next.b_sensor, first.a_sensor);
});

test("missing readings stay unknown; zero quality and high frame errors are actionable", () => {
  const [missing, low, errors] = graph([
    { a: "br", b: "light" }, { a: "br", b: "other", a_lq: 0, b_lq: 3 },
    { a: "light", b: "other", b_rssi: -61, a_err: 20, b_err: 0 },
  ]).edges;
  assert.equal(level(missing.signal), "unknown");
  assert.equal(missing.errors, null);
  assert.equal(missing.issue, "");
  assert.equal(level(low.quality, "quality"), "poor");
  assert.ok(low.issue);
  assert.equal(errors.signal, -61);
  assert.equal(errors.errors, 20);
  assert.ok(errors.issue);
});

test("four-router mesh with two sleepy children fits and labels all eight links", () => {
  const routers = [...nodes, { id: "plug", router_id: 7 }, { id: "bulb", router_id: 9 }];
  const children = ["one", "two"].map((id) => ({ id, role: "sleepy", parent: "br" }));
  const links = routers.flatMap((a, i) => routers.slice(i + 1).map((b) => ({ a: a.id, b: b.id })));
  for (const child of children) links.push({ a: "br", b: child.id, child: true });
  const { devices, edges } = graph(links, {}, [...routers, ...children]);
  for (const [width, height] of [[298, 501], [368, 501], [660, 429], [775, 429], [972, 503]]) {
    const frame = layout(devices, width, height, 1);
    assert.ok(frame.width <= width && frame.height <= height);
    const lanes = edges.map((l) => ({ l, p: frame.pos.get(l.a), q: frame.pos.get(l.b) }));
    assert.equal(edgeLabels(lanes, frame).length, links.length, `width ${width}`);
  }
});
