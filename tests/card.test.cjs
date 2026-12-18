// Exercise the data and geometry helpers from the same file HA serves, without a DOM.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");

const card = join(__dirname, "../custom_components/thread_mesh/thread-mesh-card.js");
const context = { HTMLElement: class {}, customElements: { get: () => true } };
runInNewContext(readFileSync(card, "utf8"), context);
const { network, layout, edgeLabels, level, routeOptions } = context;

test("card registers without claiming the other project's tag", () => {
  const registered = new Map([["thread-mesh-card", "existing"]]);
  const window = {};
  const customElements = { get: (tag) => registered.get(tag), define: (tag, cls) => registered.set(tag, cls) };
  runInNewContext(readFileSync(card, "utf8"), { HTMLElement: class {}, customElements, window });
  assert.equal(registered.get("thread-mesh-card"), "existing");
  assert.equal(window.customCards[0].type, "thread-mesh-diagnostics-card");
  assert.ok(registered.has(window.customCards[0].type));
});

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

const relay = { id: "plug", name: "Plug", router_id: 7 };
const routeLinks = [
  { a: "br", b: "light", a_lq: 2, b_lq: 2, a_rssi: -89 },
  { a: "light", b: "plug", a_lq: 3, b_lq: 3, a_rssi: -68 },
  { a: "plug", b: "br", a_lq: 3, b_lq: 3, a_rssi: -75 },
];
function routes(devices, reverse = false, id = "light") {
  return routeOptions(devices, devices.get(id), reverse);
}

test("direct beats the Matter relay on a tie, but not when its cost increases", () => {
  const { devices } = graph(routeLinks, {}, [...nodes, relay]);
  devices.get("light").routes = { 3: { cost: 2, via: 7, lq: 2 } };
  const { best, options } = routes(devices);
  assert.equal(best.direct, true);
  assert.equal(best.total, 2);
  assert.equal(options[1].hint, true);
  assert.equal(options[1].costs.join("+"), "1+1");

  devices.get("light").routes[3].lq = 1;
  assert.equal(routes(devices).best.first.id, "plug");
  assert.equal(routes(devices).options[1].total, 4);
  assert.equal(routes(devices, true).best.direct, true);
});

test("reported next hop constrains estimates; an alternate still loses a direct tie", () => {
  const { devices } = graph(routeLinks, {}, [...nodes, relay]);
  const entry = { cost: 2, lq: 2, direct: true, next_hop: 7, next_cost: 1 };
  devices.get("light").routes = { 3: entry };
  assert.equal(routes(devices).best.direct, true);
  assert.equal(routes(devices).options[1].relay, true);
  assert.equal(routes(devices).relayName, "Plug");
  entry.direct = false;
  assert.equal(routes(devices).best.first.id, "plug");
  assert.equal(routes(devices, true).best.direct, true);
  entry.next_cost = 3;
  assert.ok(!routes(devices).best);
  entry.next_hop = 0;
  assert.equal(routes(devices).relayName, "Router 0");
  assert.ok(!routes(devices).best);
});

test("a contradictory report at an intermediate router blocks a full estimate", () => {
  const { devices } = graph(routeLinks.slice(1), {}, [...nodes, relay]);
  devices.get("plug").routes = { 3: { direct: false, next_hop: 4 } };
  assert.ok(!routes(devices).best);
});

test("scan coverage counts only one-sided signal pairs and distinguishes missing data", () => {
  const { edges } = graph([
    { a: "br", b: "light", a_rssi: -80, b_rssi: -65 },
    { a: "br", b: "plug", a_rssi: -73 },
    { a: "plug", b: "light" },
  ]);
  assert.match(edges[0].issue, /15 dB imbalance/);
  assert.equal(edges[1].issue, "");
  const summary = context.scanSummary({ status: "partial", expected: 3, responded: 2, extended: 1 }, edges);
  assert.match(summary, /2\/3 routers responded · 1 with extended data · 1 one-sided RSSI link$/);
  assert.match(context.scanSummary({ status: "failed", expected: null, extended: 0 }, []), /unknown/);
  assert.equal(context.scanSummary(null, edges), "");
});

test("Matter coverage stays visible even with all requested neighbor tables", () => {
  const scan = { source: "matter", status: "ok", expected: 2, responded: 2, extended: null };
  const banner = context.scanBanner(scan, []);
  assert.match(banner, /2\/2 Matter devices returned neighbor tables/);
  assert.match(banner, /devices and links may be missing/);
  assert.doesNotMatch(banner, /OTBR|extended|routers responded|null/);
  assert.match(context.scanBanner({ ...scan, status: "partial", responded: 1 }, []), /Partial Matter scan.*1\/2/);
  assert.match(context.scanBanner({ ...scan, status: "failed", responded: 0 }, []), /Matter scan failed.*0\/2/);
  assert.match(context.scanBanner({ ...scan, expected: 0 }, []), /No Matter neighbor tables requested/);
  assert.equal(context.scanBanner({ status: "ok" }, []), "");
});

test("compatibility report includes counts, never raw names, IDs, timestamps or free-form errors", () => {
  const secret = "private-identifier";
  const attrs = { network: secret, integration_version: "0.9.0", border_router: secret,
    nodes: [{ role: "router", name: secret, id: secret, matter: "ok" }, { matter: "offline" }, { matter: secret }],
    links: [{ a: secret, a_rssi: -74, b_rssi: null }], snapshots: [123456789],
    scan: { source: "combined", status: "partial", otbr_unavailable: true, matter_expected: 3,
      matter_responded: 1, last_success: 123456789, changes: [{ name: secret }] } };
  const report = context.compatibilityReport(attrs, "2026.12.2");
  assert.match(report, /Thread Mesh 0.9.0.*Home Assistant 2026.12.2/);
  assert.match(report, /OTBR unavailable/);
  assert.match(report, /Matter.*1\/3.*offline: 1/);
  assert.match(report, /Devices: 3.*Links: 1.*RSSI directions: 1/);
  const matter = context.compatibilityReport({ ...attrs, scan: { source: "matter", status: "ok", expected: 2, responded: 2 } });
  assert.match(matter, /Matter.*2\/2/);
  assert.doesNotMatch(matter, /OTBR/);
  const otbr = context.compatibilityReport({ ...attrs, scan: { source: "otbr", status: "ok", expected: 4, responded: 4, extended: 3 } });
  assert.match(otbr, /OTBR.*4\/4.*3 extended/);
  assert.doesNotMatch(otbr, /Matter/);
  const malformed = context.compatibilityReport({ ...attrs, integration_version: secret,
    scan: { status: secret, source: secret, responded: secret, expected: secret } }, secret);
  assert.doesNotMatch([report, matter, otbr, malformed].join(), /private-identifier|123456789|-74/);
});

test("combined scan keeps OTBR and Matter denominators separate, including fallback", () => {
  const scan = { source: "combined", status: "ok", expected: 4, responded: 4, extended: 3,
    matter_expected: 5, matter_responded: 2 };
  const banner = context.scanBanner(scan, []);
  assert.match(banner, /OTBR \+ Matter scan.*4\/4 routers responded.*3 with extended data.*2\/5 Matter/);
  const fallback = context.scanBanner({ ...scan, status: "partial", otbr_unavailable: true }, []);
  assert.match(fallback, /Partial OTBR \+ Matter scan.*2\/5 Matter.*OTBR unavailable/);
  assert.doesNotMatch(fallback, /routers responded|extended data/);
  assert.match(context.scanBanner({ ...scan, source: "otbr" }, []), /OTBR scan.*4\/4 routers responded/);
});

function cardStub() {
  const card = Object.create(runInNewContext("ThreadMeshCard.prototype", context));
  const elements = new Map();
  return Object.assign(card, {
    _el(selector) {
      if (!elements.has(selector)) elements.set(selector, {});
      return elements.get(selector);
    },
    shadowRoot: {}, _resize: { disconnect() {} }, toggleAttribute() {},
    _header() {}, _map() {}, _detail() {}, _rows() {},
  });
}

test("losing OTBR exits routes and removes border actions without blaming neighbor-only routers", () => {
  const card = cardStub();
  card.setConfig({ entity: "sensor.mesh" });
  const show = (scan, border_router) => {
    card.hass = { states: { "sensor.mesh": { entity_id: "sensor.mesh", state: "3", attributes: {
      nodes: [...nodes, relay, { id: "offline", matter: "offline" }], links: routeLinks, scan, border_router,
    } } } };
  };
  const button = card._el('.tools [data-metric="routes"]');
  show({ source: "combined" }, "br");
  assert.equal(button.hidden, false);
  assert.match(card._device(card._devices.get("light")), /data-metric="routes"/);
  card._metric = "routes";
  card._selection = "light";
  for (const scan of [{ source: "combined", otbr_unavailable: true }, { source: "matter" }]) {
    show(scan, scan.otbr_unavailable ? "br" : null);
    assert.equal(card._metric, "signal");
    assert.equal(button.hidden, true);
    assert.equal(card._devices.get("plug").issue, "");
    assert.equal(card._devices.get("offline").issue, "Offline in Matter");
    assert.ok(!routes(card._devices).best);
    assert.doesNotMatch(card._device(card._devices.get("light")), /data-metric="routes"|goes offline/);
  }
});

test("unknown sensor waits for diagnostics, then renders a failed empty Matter scan", () => {
  const card = cardStub();
  card.setConfig({ entity: "sensor.mesh" });
  const show = (scan) => {
    card.hass = { states: { "sensor.mesh": { entity_id: "sensor.mesh", state: "unknown",
      attributes: { nodes: [], links: [], border_router: null, scan } } } };
  };
  show(null);
  assert.match(card.shadowRoot.innerHTML, /Waiting for Thread network diagnostics/);
  assert.doesNotMatch(card.shadowRoot.innerHTML, /from the border router/);
  show({ source: "matter", status: "failed", expected: 2, responded: 0 });
  assert.equal(card._devices.size, 0);
  assert.match(card._overview(), /No signal measurements reported/);
});

test("network switch discards stale Rewind results and scopes history by config entry", async () => {
  const card = cardStub();
  card.setConfig({});
  let resolve;
  const show = (id) => {
    const entity_id = `sensor.${id}`;
    const entities = { [entity_id]: { config_entry_id: id } };
    const states = { [entity_id]: { entity_id, state: "2", attributes: {
      nodes, links: [], border_router: null, snapshots: [1], scan: { source: "matter" },
    } } };
    for (const key of ["b", "a"]) {
      const sensor = `sensor.signal_${key}`;
      entities[sensor] = { entity_id: sensor, platform: "thread_mesh", device_id: "lamp", config_entry_id: key };
      states[sensor] = { attributes: { extended_address: "light" } };
    }
    card.hass = { states, entities, callWS: () => new Promise((done) => { resolve = done; }) };
  };
  show("a");
  card._selection = "light";
  const pending = card._rewind(1);
  show("b");
  resolve({ updated: 1, nodes: [], links: [] });
  await pending;
  assert.equal(card._snapshot, null);
  assert.equal(card._selection, null);
  assert.equal(card._devices.get("light").sensor, "sensor.signal_b");
});

test("rewind compares matching receivers, not opposite or absent readings", () => {
  const old = graph([{ a: "br", b: "light", a_rssi: -65, b_rssi: -60 }]);
  const current = graph([{ a: "light", b: "br", b_rssi: -75 }]);
  assert.equal(context.compareScans(old, current).length, 1);
  assert.match(context.compareScans(old, current)[0], /−65 → −75 dBm/);
  assert.deepEqual([...context.compareScans(current, current)], []);
});

test("rewind separates changed parents, devices and links", () => {
  const child = { id: "child", name: "Sensor", parent: "br" };
  const old = graph([{ a: "br", b: "child" }], {}, [...nodes, child, relay]);
  const current = graph([{ a: "light", b: "child" }], {}, [...nodes, { ...child, parent: "light" }]);
  const changes = context.compareScans(old, current).join(" / ");
  assert.match(changes, /Sensor: Thread br → Thread ight/);
  assert.match(changes, /Plug: no longer seen/);
  assert.match(changes, /link no longer reported/);
  assert.match(changes, /newly reported link/);
});

test("incomplete or contradictory data doesn't invent a preferred route", () => {
  for (const lq of [0, undefined, null]) {
    const { devices } = graph([{ ...routeLinks[0], b_lq: lq }]);
    assert.equal(routes(devices).options.length, 0);
  }
  const { devices } = graph(routeLinks, {}, [...nodes, relay]);
  devices.get("light").routes = { 3: { cost: 0 } };
  assert.equal(routes(devices).best, null);
  devices.get("light").routes[3].cost = 1;
  assert.equal(routes(devices).best, null);
  devices.get("light").routes[3] = { cost: 2, lq: 0 };
  assert.equal(routes(devices).options.length, 1);
  devices.get("plug").routes = { 3: { cost: 0 } };
  assert.equal(routes(devices).options.length, 0);
});

test("routes to children follow the parent, count router costs only and never loop", () => {
  const child = { id: "child", parent: "light", role: "sleepy" };
  const { devices } = graph([
    routeLinks[1], { a: "plug", b: "other", a_lq: 2, b_lq: 3 },
    { a: "other", b: "br", a_lq: 3, b_lq: 3 },
    { a: "child", b: "light", child: true, a_lq: 3, b_lq: 3 },
    { a: "child", b: "br", child: true, a_lq: 3, b_lq: 3 },
  ], {}, [...nodes, relay, child, { id: "other", router_id: 0 }]);
  const up = routes(devices, false, "child").best;
  assert.equal(up.nodes.map((n) => n.id).join(","), "child,light,plug,other,br");
  assert.equal(up.total, 4);
  assert.equal(up.costs[0], null);
  assert.equal(routes(devices, true, "child").best.nodes.at(-1).id, "child");
  devices.get("child").parent = "br";
  assert.equal(routes(devices, true, "child").best.total, 0);
  devices.get("child").parent = null;
  assert.equal(routes(devices, false, "child").best, undefined);
  assert.equal(routes(devices).options.length, 1);
});

test("removal preview separates children, broken paths, alternatives and unknown links", () => {
  const { devices } = graph([
    ...routeLinks,
    { a: "plug", b: "far", a_lq: 2, b_lq: 3 },
    { a: "br", b: "far", a_lq: 3 },
    { a: "light", b: "other", a_lq: 0, b_lq: 2 },
    { a: "plug", b: "lock", child: true },
  ], {}, [...nodes, relay, { id: "far", router_id: 5 }, { id: "other", router_id: 6 },
    { id: "lock", parent: "plug", role: "sleepy" }]);
  const impact = context.removalImpact(devices, devices.get("plug"));
  assert.equal(impact.children.map((n) => n.id).join(), "lock");
  assert.equal(impact.lost.map((n) => n.id).join(), "far");
  assert.equal(impact.remaining.map((n) => n.id).join(), "light");
  assert.equal(context.removalImpact(devices, devices.get("br")), null);
  assert.equal(routes(devices, false, "far").best.first.id, "plug");
});

test("64-device overviews keep every target distinct without a room-sized canvas", () => {
  for (const [count, parents] of [[8, 8], [8, 2], [1, 1], [32, 1], [32, 32], [0, 0], [8, 0]]) {
    const nodes = Array.from({ length: 64 }, (_, i) => i < count
      ? { id: "r" + i, role: "router", router_id: i }
      : { id: "c" + i, role: "sleepy", parent: parents ? "r" + i % parents : null });
    const { devices } = graph([], {}, nodes);
    for (const width of [350, 800]) {
      const frame = layout(devices, width, 456, 1);
      assert.ok(frame.width <= 1500 && frame.height <= 1500, JSON.stringify([count, parents, frame.width, frame.height]));
      assert.equal(frame.pos.size, 64);
      const placed = [];
      for (const id of devices.keys()) {
        const { x, y } = frame.pos.get(id);
        assert.ok(x >= 17 && y >= 17 && x <= frame.width - 17 && y <= frame.height - 17);
        for (const p of placed) assert.ok(Math.hypot(x - p.x, y - p.y) >= 38);
        placed.push({ x, y });
      }
    }
  }
});

test("focused large-map views center the device and preserve route hop order", () => {
  const devices = [...nodes, relay, ...Array.from({ length: 8 }, (_, i) => ({ id: "c" + i, parent: "light" }))];
  const all = graph([], {}, devices).devices;
  const focus = all.get("light");
  const star = layout(all, 832, 460, 1, focus);
  assert.equal(star.width, 832);
  assert.equal(star.height, 460);
  assert.equal(star.pos.get("light").x, 416);
  const path = { nodes: ["c0", "light", "plug", "br"].map((id) => all.get(id)) };
  const frame = layout(path.nodes, 350, 440, 1, focus, path);
  assert.ok(frame.height <= 440);
  assert.equal(frame.pos.size, 4);
  const y = path.nodes.map(n => frame.pos.get(n.id).y);
  assert.deepEqual(y, [...y].sort((a, b) => a - b));
});

test("side-mounted children fit the full demo mesh at phone width", () => {
  const routers = [...nodes, relay, { id: "bulb", router_id: 9 }];
  const children = ["light", "bulb"].flatMap((parent) =>
    [1, 2].map((i) => ({ id: parent + i, parent, role: "sleepy" })));
  const { devices } = graph([], {}, [...routers, ...children]);
  const frame = layout(devices, 352, 504, 1);
  assert.equal(frame.width, 352);
  assert.equal(frame.height, 504);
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
