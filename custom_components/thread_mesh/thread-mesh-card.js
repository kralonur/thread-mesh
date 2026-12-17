// Thread Mesh — dependency-free Home Assistant dashboard card.
const ROLE = {
  leader: "Leader", router: "Router", reed: "REED", end_device: "End device",
  sleepy: "Sleepy", detached: "Detached", unknown: "Unknown",
};
const METRICS = {
  signal: { name: "Signal", icon: "signal", unit: "dBm", ranges: ["≥ −70", "−71 to −80", "−81 to −88", "< −88"] },
  quality: { name: "Quality", icon: "chart-bar", unit: "LQ", ranges: ["3", "2", "1", "0"] },
  errors: { name: "Errors", icon: "alert-circle-outline", unit: "Frame errors", ranges: ["< 5%", "5–10%", "10–20%", "≥ 20%"] },
  routes: { name: "Routes", icon: "routes" },
};
const LEVELS = ["strong", "fair", "weak", "poor", "unknown"];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const icon = (name) => `<ha-icon icon="mdi:${name}" aria-hidden="true"></ha-icon>`;
const fmt = (v, suffix = "") => Number.isFinite(v) ? `${String(v).replace("-", "−")}${suffix}` : "—";
const pct = (v) => fmt(v, "%");
const min = (a, b) => a == null ? b ?? null : b == null ? a : Math.min(a, b);
const weakest = (a, b) => (a.signal ?? Infinity) - (b.signal ?? Infinity);
const byName = (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true });
const peerOf = (link, id) => link.a === id ? link.b : link.a;

function level(value, metric = "signal") {
  if (value == null) return "unknown";
  if (metric === "quality") return LEVELS[3 - value];
  if (metric === "errors") return value < 5 ? "strong" : value < 10 ? "fair" : value < 20 ? "weak" : "poor";
  return value >= -70 ? "strong" : value >= -80 ? "fair" : value >= -88 ? "weak" : "poor";
}

function issueText(link) {
  const reasons = [];
  if (link.signal != null && link.signal < -80) reasons.push(`${fmt(link.signal)} dBm`);
  if (link.quality != null && link.quality < 2) reasons.push(`LQ ${link.quality}`);
  if (link.errors >= 20) reasons.push(`${pct(link.errors)} errors`);
  return reasons.join(" · ");
}

function network(state, hass) {
  const { nodes, links, border_router: br } = state.attributes;
  const devices = new Map();
  const signals = new Map();
  const directions = new Map();
  const icons = new Map();
  // Registry IDs survive user renames. Resolve link history by receiver and peer,
  // not by guessing an entity_id from the device's display name.
  for (const e of Object.values(hass.entities ?? {})) {
    if (!e.device_id) continue;
    const attrs = hass.states[e.entity_id]?.attributes;
    if (e.platform === "thread_mesh") {
      if (attrs?.extended_address) signals.set(attrs.extended_address, e);
      if (attrs?.peer_extended_address) directions.set(`${e.device_id}:${attrs.peer_extended_address}`, e.entity_id);
    } else if (e.platform === "matter") {
      const domain = e.entity_id.split(".")[0];
      const glyph = { light: "lightbulb-outline", switch: attrs?.device_class === "outlet" ? "power-socket-eu" : "toggle-switch-outline",
        cover: "blinds-horizontal", lock: "lock-outline", fan: "fan", climate: "thermostat", event: "gesture-tap-button" }[domain];
      if (glyph) icons.set(e.device_id, glyph);
    }
  }
  function add(n) {
    const border = n.border_router || n.id === br;
    const router = border || n.router_id != null || ["router", "leader"].includes(n.role);
    const sensor = signals.get(n.id);
    const deviceId = n.device_id || (border ? hass.entities?.[state.entity_id]?.device_id : sensor?.device_id);
    const device = hass.devices?.[deviceId];
    const area = hass.areas?.[device?.area_id]?.name;
    const issue = n.matter === "offline" ? "Offline in Matter" : n.role === "detached" ? "Detached"
      : (router || n.matter) && n.otbr !== "ok" && n.matter !== "ok" ? "No diagnostic response" : "";
    devices.set(n.id, {
      ...n, deviceId, border, router, area, issue, links: [], sensor: sensor?.entity_id,
      name: (!border && device?.name_by_user) || n.name || `Thread ${n.id.slice(-4)}`,
      kind: border ? "Border router" : ROLE[n.role] || "Unknown",
      icon: border ? "router-wireless" : icons.get(deviceId) || (router ? "access-point" : n.role === "sleepy" ? "sleep" : "chip"),
    });
  }
  nodes.forEach(add);
  const edges = links.map((raw) => {
    const l = {
      ...raw, key: [raw.a, raw.b].sort().join(":"), signal: min(raw.a_rssi, raw.b_rssi),
      quality: min(raw.a_lq, raw.b_lq), errors: raw.a_err == null && raw.b_err == null ? null : Math.max(raw.a_err ?? 0, raw.b_err ?? 0),
    };
    l.issue = issueText(l);
    l.severe = level(l.signal) === "poor" || l.quality === 0 || l.errors >= 20;
    for (const end of ["a", "b"]) {
      if (!devices.has(l[end])) add({ id: l[end] });
      const device = devices.get(l[end]);
      device.links.push(l);
      l[`${end}_sensor`] = directions.get(`${device.deviceId}:${peerOf(l, device.id)}`);
    }
    l.name = `${devices.get(l.a).name} ↔ ${devices.get(l.b).name}`;
    return l;
  });
  for (const n of devices.values()) {
    n.links.sort(weakest);
    n.signal = n.links.find((l) => n.parent ? peerOf(l, n.id) === n.parent : !l.child)?.signal ?? null;
  }
  return { devices, edges };
}

// Build paths backwards from the destination. A router's two-way LQ can
// differ from its peer's estimate. Never use RSSI or a one-sided LQ as cost.
function routeOptions(devices, device, reverse) {
  const border = [...devices.values()].find((n) => n.border);
  const router = device.router ? device : devices.get(device.parent);
  if (!border || !router?.router || device === border) return {};
  const [start, end] = reverse ? [border, router] : [router, border];
  const report = (n) => n.routes?.[end.router_id];
  const initial = { nodes: [end], costs: [], total: 0 };
  const options = [], visited = new Set(), queue = new Map([[end, initial]]);
  // Keep one best onward path per relay, never routing back through start.
  const compare = (a, b) => a.total - b.total || Number(b.direct) - Number(a.direct)
    || Number(b.hint) - Number(a.hint) || a.nodes.length - b.nodes.length || byName(a.nodes[1], b.nodes[1]);
  if (start === end) options.push(initial);
  while (queue.size && start !== end) {
    const path = [...queue.values()].sort(compare)[0];
    const next = path.nodes[0];
    queue.delete(next);
    visited.add(next);
    for (const link of next.links) {
      const from = devices.get(peerOf(link, next.id));
      if (link.child || !from?.router || visited.has(from)) continue;
      const lq = from.routes?.[next.router_id]?.lq ?? Math.min(link.a_lq ?? 0, link.b_lq ?? 0);
      const cost = [0, 4, 2, 1][lq];
      if (!cost) continue;
      const entry = report(from);
      const option = { nodes: [from, ...path.nodes], first: next, costs: [cost, ...path.costs], total: cost + path.total,
        direct: next === end, hint: entry?.via != null && entry.via === next.router_id };
      if (from === start) options.push(option);
      else if ((entry?.cost == null || entry.cost === option.total)
        && (!queue.has(from) || compare(option, queue.get(from)) < 0)) queue.set(from, option);
    }
  }
  options.sort(compare);
  const reported = start === end ? null : report(start)?.cost;
  // Don't draw a preferred path if the reported cost contradicts our snapshot.
  const best = reported == null || reported === options[0]?.total ? options[0] : null;
  if (device !== router) {
    for (const path of options) {
      if (reverse) { path.nodes.push(device); path.costs.push(null); }
      else { path.nodes.unshift(device); path.costs.unshift(null); }
    }
  }
  return { options, best, reported };
}

// A stable router ring, with children outside their parent's sector. Keep the
// labels in CSS pixels; grow the scrollable canvas rather than shrinking text.
function layout(devices, width, height, zoom) {
  const small = width < 720;
  const nodes = [...devices.values()];
  const routers = nodes.filter((n) => n.router).sort((a, b) => Number(b.border) - Number(a.border)
    || (a.router_id ?? 99) - (b.router_id ?? 99) || a.id.localeCompare(b.id));
  const pos = new Map();
  const polar = (id, angle, r) => pos.set(id, { x: Math.sin(angle) * r, y: -Math.cos(angle) * r });
  const circle = 2 * Math.PI;
  routers.forEach((router, i) => {
    const angle = circle * i / routers.length;
    polar(router.id, angle, routers.length === 1 ? 0 : 1);
    const kids = nodes.filter((n) => !n.router && n.parent === router.id).sort(byName);
    kids.forEach((n, j) => {
      if (routers.length === 1) polar(n.id, circle * j / kids.length + Math.PI / 2, 1);
      else if (i === 0 && kids.length === 2 && routers.length <= 4) {
        pos.set(n.id, { x: j ? 1 : -1, y: small ? -2.1 : -1.36 });
      } else {
        const spacing = Math.min(0.75, circle / routers.length / kids.length);
        polar(n.id, angle + (j - (kids.length - 1) / 2) * spacing, 1.95);
      }
    });
  });
  const loose = nodes.filter((n) => !pos.has(n.id)).sort(byName);
  const bottom = Math.max(0, ...[...pos.values()].map((p) => p.y)) + 1;
  loose.forEach((n, i) => pos.set(n.id, { x: i % 4, y: bottom + Math.floor(i / 4) }));
  const points = [...pos.values()];
  const padX = small ? Math.min(74, width * 0.177) : Math.min(119, width * 0.155);
  const padY = small ? 48 : 42;
  const nodeWidth = Math.round(padX * 2 - (small ? 14 : 32));
  function fit(axis, room, pad) {
    const coords = points.map((p) => p[axis]);
    const start = Math.min(...coords), span = Math.max(...coords) - start;
    // sin(π) isn't exactly zero; don't stretch a vertical pair into a diagonal.
    for (const p of points) p[axis] = span > 1e-6 ? pad + (p[axis] - start) * (room - pad * 2) / span : room / 2;
  }
  fit("x", width, padX);
  fit("y", height, padY);
  let scale = 1;
  points.forEach((p, i) => {
    for (const q of points.slice(i + 1)) {
      const gap = Math.max(Math.abs(p.x - q.x) / (nodeWidth + 16), Math.abs(p.y - q.y) / (small ? 96 : 84));
      if (gap) scale = Math.max(scale, 1 / gap);
    }
  });
  scale *= zoom;
  for (const p of points) {
    p.x = (p.x - padX) * scale + padX;
    p.y = (p.y - padY) * scale + padY;
  }
  return { pos, nodeWidth, small, width: (width - padX * 2) * scale + padX * 2, height: (height - padY * 2) * scale + padY * 2 };
}

function edgeLabels(lanes, graph) {
  // Prefer midpoints, but keep badges away from other badges, nodes and crossings.
  const labels = [];
  for (const { l, p, q } of lanes) {
    for (const t of [0.5, 0.375, 0.625, 0.25, 0.75]) {
      const x = p.x + (q.x - p.x) * t, y = p.y + (q.y - p.y) * t;
      const dx = graph.nodeWidth / 2 + (graph.small ? 20 : 26);
      if ([...graph.pos.values()].some((v) => Math.abs(v.x - x) < dx && Math.abs(v.y - y) < (graph.small ? 48 : 43))) continue;
      if (labels.some((v) => Math.abs(v.x - x) < 54 && Math.abs(v.y - y) < 28)) continue;
      const crossing = lanes.some(({ l: other, p: a, q: b }) => {
        if (l === other) return false;
        const dx = b.x - a.x, dy = b.y - a.y;
        const u = ((x - a.x) * dx + (y - a.y) * dy) / (dx * dx + dy * dy);
        return u > 0 && u < 1 && Math.abs(a.x + u * dx - x) < 22 && Math.abs(a.y + u * dy - y) < 15;
      });
      if (!crossing) { labels.push({ l, x, y }); break; }
    }
  }
  return labels;
}

class ThreadMeshCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._resize = new ResizeObserver(() => this._map(true));
    this.shadowRoot.addEventListener("click", (event) => this._click(event));
    for (const type of ["pointerover", "pointerout"]) {
      this.shadowRoot.addEventListener(type, (event) => {
        const item = event.target.closest("[data-pick]");
        if (event.pointerType !== "mouse" || !item || item.contains(event.relatedTarget)) return;
        const selector = `[data-pick="${CSS.escape(item.dataset.pick)}"]`;
        for (const other of this.shadowRoot.querySelectorAll(selector)) {
          other.classList.toggle("highlight", type === "pointerover");
        }
      });
    }
    this.shadowRoot.addEventListener("input", (event) => {
      const field = event.target.name;
      if (!["query", "filter", "sort"].includes(field)) return;
      this._options[field] = event.target.value;
      this._rows();
    });
    this.shadowRoot.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && e.target.tagName !== "INPUT") this._select(null);
    });
  }

  static getStubConfig() { return {}; }
  getCardSize() { return 15; }
  getGridOptions() { return { columns: "full", min_columns: 6 }; }
  connectedCallback() { if (this._el(".viewport")) this._resize.observe(this._el(".viewport")); }
  disconnectedCallback() { this._resize.disconnect(); }
  _el(selector) { return this.shadowRoot.querySelector(selector); }

  setConfig(config) {
    this._config = config ?? {};
    this._state = null;
    this._selection = this._previous = null;
    this._metric = "signal";
    this._reverse = false;
    this._compare = null;
    this._zoom = 1;
    this._tab = "links";
    this._options = { filter: "all", query: "", sort: "weak" };
    if (this._el(".viewport")) this._controls();
    if (this._hass) this.hass = this._hass;
  }

  set hass(hass) {
    const old = this._hass;
    this._hass = hass;
    if (!this._config) return;
    const state = this._config.entity ? hass.states[this._config.entity]
      : hass.states[this._state?.entity_id] ?? Object.values(hass.states).find((s) =>
        s.entity_id.startsWith("sensor.") && Array.isArray(s.attributes.nodes) && Array.isArray(s.attributes.links));
    if (this._state === state && this.shadowRoot.childElementCount && old?.devices === hass.devices
      && old?.areas === hass.areas && old?.entities === hass.entities && old?.themes?.darkMode === hass.themes?.darkMode) return;
    this._state = state;
    this.toggleAttribute("dark", !!hass.themes?.darkMode);
    const attrs = state?.attributes;
    if (!Array.isArray(attrs?.nodes) || !Array.isArray(attrs.links) || ["unavailable", "unknown"].includes(state.state)) {
      this._resize.disconnect();
      this.shadowRoot.innerHTML = `${STYLE}<ha-card><div class="empty">${icon("access-point-off")}<b>Thread mesh unavailable</b>
        ${state ? "Waiting for network diagnostics from the border router." : "Check the Thread Mesh integration and network sensor."}</div></ha-card>`;
      return;
    }
    const graph = network(state, hass);
    this._devices = graph.devices;
    this._links = graph.edges;
    if (!this._selected() || (this._metric === "routes" && this._selected().border)) {
      this._selection = this._previous = this._compare = null;
      this._reverse = false;
    }
    if (!this._el(".viewport")) this._shell();
    this._header();
    this._map();
    this._detail();
    this._rows();
  }

  _shell() {
    this.shadowRoot.innerHTML = `${STYLE}<ha-card><div class="wrap">
      <header></header><div class="notice" role="status"></div>
      <main>
        <section class="map" aria-label="Mesh topology">
          <div class="tools"><div class="segments">${Object.entries(METRICS).map(([key, m]) =>
            `<button data-metric="${key}">${icon(m.icon)}${m.name}</button>`).join("")}</div>
            <div class="zoom">${[["out", "minus", "Zoom out"], ["reset", "image-filter-center-focus", "Reset map"], ["in", "plus", "Zoom in"]]
              .map(([action, glyph, label]) => `<button data-zoom="${action}" title="${label}" aria-label="${label}">${icon(glyph)}</button>`).join("")}</div>
          </div>
          <div class="viewport"><div class="scene"></div></div>
          <div class="legend"></div>
        </section>
        <aside></aside>
      </main>
      <section class="table">
        <div class="toolbar"><div class="tabs">${["links", "devices"].map((tab) =>
          `<button data-tab="${tab}">${icon(tab === "links" ? "link-variant" : "devices")}${tab === "links" ? "Links" : "Devices"} <span></span></button>`).join("")}</div>
          <div class="controls"><label class="search">${icon("magnify")}<input type="search" name="query" aria-label="Search devices" placeholder="Search devices"></label>
          <label class="choice">${icon("filter-variant")}<select name="filter" aria-label="Filter results"></select>${icon("chevron-down")}</label>
          <label class="choice">${icon("sort")}<select name="sort" aria-label="Sort results"></select>${icon("chevron-down")}</label></div>
        </div>
        <div class="results"></div>
      </section>
    </div></ha-card>`;
    this._controls();
    const viewport = this._el(".viewport");
    this._resize.observe(viewport);
    // Touch uses native scrolling. Let mouse users drag a zoomed map, too.
    viewport.addEventListener("pointerdown", (e) => {
      if (e.pointerType !== "mouse" || e.button || !viewport.classList.contains("pannable")) return;
      const left = viewport.scrollLeft, top = viewport.scrollTop;
      viewport.onpointermove = (move) => {
        if (!move.buttons) { viewport.onpointermove = null; return; }
        if (Math.hypot(move.clientX - e.clientX, move.clientY - e.clientY) < 5) return;
        viewport.setPointerCapture(e.pointerId);
        viewport.scrollTo(left + e.clientX - move.clientX, top + e.clientY - move.clientY);
      };
      viewport.onpointerup = viewport.onpointercancel = () => { viewport.onpointermove = null; };
    });
  }

  _header() {
    const { network, updated } = this._state.attributes;
    const time = updated ? new Date(updated * 1000) : new Date(this._state.last_updated);
    this._el("header").innerHTML = `<div class="brand">${icon("graph-outline")}</div>
      <div class="title"><h1>${esc(this._config.title ?? "Thread mesh")}</h1>
        <div class="network"><i></i>${esc(network || this._state.entity_id)}</div></div>
      <span class="updated"><span>Updated </span><ha-relative-time></ha-relative-time></span>
      <button class="outline refresh" data-refresh aria-label="Refresh network" ${this._pending ? "disabled" : ""}>
        ${icon("refresh")}<span>${this._pending ? "Refreshing…" : "Refresh"}</span></button>`;
    const relative = this._el("ha-relative-time");
    relative.hass = this._hass;
    relative.datetime = time;
    relative.title = time.toLocaleString();
  }

  _selected() {
    return this._devices?.get(this._selection) || this._links?.find((l) => l.key === this._selection);
  }

  _route() {
    const device = this._selected();
    if (this._metric !== "routes" || !device?.id || device.border) return null;
    const result = routeOptions(this._devices, device, this._reverse);
    const path = result.options?.find((p) => p.first?.id === this._compare) || result.best;
    return { ...result, path };
  }

  _map(center = false) {
    const viewport = this._el(".viewport");
    if (!viewport?.clientWidth) return;
    const metric = this._metric;
    const m = METRICS[metric];
    for (const el of this.shadowRoot.querySelectorAll(".tools [data-metric]")) el.setAttribute("aria-pressed", el.dataset.metric === metric);
    this._el('[data-zoom="out"]').disabled = this._zoom <= 1;
    this._el('[data-zoom="in"]').disabled = this._zoom >= 2.5;
    const routing = metric === "routes";
    const route = this._route();
    const path = route?.path;
    this._el(".legend").innerHTML = routing
      ? (path ? `<span><i class="route-color"></i>${path === route.best ? "Estimated path" : "Comparison path"}</span><span>Arrows show direction · Numbers show cost</span>`
        : route ? "No route estimate for this direction" : "Select a device to trace its route to the border router")
      : `<b>${m.unit}</b>` + m.ranges.map((range, i) =>
      `<span><i class="${LEVELS[i]}"></i>${esc(range)}</span>`).join("") + `<span class="child-key">Child link</span>`;
    const scene = this._el(".scene");
    if (!this._devices.size) {
      scene.removeAttribute("style");
      scene.innerHTML = `<div class="empty">No devices reported in this poll.</div>`;
      return;
    }
    const graph = layout(this._devices, viewport.clientWidth, viewport.clientHeight, this._zoom);
    const { pos, width, height, small, nodeWidth } = graph;
    const selected = this._selected();
    const step = (l) => path?.nodes.findIndex((n, i, nodes) =>
      (l.a === n.id || l.b === n.id) && peerOf(l, n.id) === nodes[i + 1]?.id) ?? -1;
    const focused = (l) => routing ? step(l) >= 0 : !selected || selected === l || selected.links?.includes(l);
    const active = (n) => !selected || selected === n || n.links.some(focused) || (routing && n.border);
    const lanes = this._links.map((l) => ({ l, p: pos.get(l.a), q: pos.get(l.b) })).sort((a, b) => a.l.key.localeCompare(b.l.key));
    const value = (l) => metric === "errors" ? pct(l.errors) : fmt(l[metric]);
    const title = (l) => esc(`${l.name}: ${value(l)} ${metric === "errors" ? "frame errors" : m.unit}`);
    scene.style.width = `${width}px`;
    scene.style.height = `${height}px`;
    scene.classList.toggle("compact", small);
    scene.style.setProperty("--node-w", `${nodeWidth}px`);
    const edges = lanes.map(({ l, p, q }) => routing
      ? `<g class="edge route-color${l.child ? " child" : ""}${focused(l) ? " selected" : " dim"}"><path d="M${p.x},${p.y} L${q.x},${q.y}"/></g>`
      : `<g class="edge ${level(l[metric], metric)}${l.child ? " child" : ""}${focused(l) ? "" : " dim"}${selected === l ? " selected" : ""}" data-pick="${esc(l.key)}">
      <title>${title(l)}</title><path d="M${p.x},${p.y} L${q.x},${q.y}"/><path class="hit" d="M${p.x},${p.y} L${q.x},${q.y}"/></g>`).join("");
    const labels = edgeLabels(routing ? lanes.filter(({ l }) => focused(l)) : lanes, graph).map(({ l, x, y }) => {
      if (routing) {
        const i = step(l), a = pos.get(path.nodes[i].id), b = pos.get(path.nodes[i + 1].id);
        return `<span class="badge route-color" style="left:${x}px;top:${y}px"><b style="transform:rotate(${Math.atan2(b.y - a.y, b.x - a.x)}rad)">➜</b>${path.costs[i] ?? ""}</span>`;
      }
      return `<button class="badge ${level(l[metric], metric)}${focused(l) ? "" : " dim"}" style="left:${x}px;top:${y}px" data-pick="${esc(l.key)}" aria-label="${title(l)}" title="${title(l)}">${value(l)}</button>`;
    }).join("");
    const nodes = [...this._devices.values()].map((n) => {
      const p = pos.get(n.id);
      const sub = `${n.border ? ROLE[n.role] || n.kind : n.kind}${n.router_id != null ? ` · ID ${n.router_id}` : ""}`;
      return `<button class="node ${n.border ? "border" : ""}${active(n) ? "" : " dim"}${selected === n ? " selected" : ""}"
        style="left:${p.x}px;top:${p.y}px" data-pick="${esc(n.id)}" title="${esc(`${n.name} · ${sub}`)}">
        <span class="glyph">${icon(n.icon)}</span><span class="caption"><b>${esc(n.name)}</b><small>${esc(sub)}</small></span>
        ${n.issue ? `<span class="warning">${icon("alert-circle")}</span>` : ""}</button>`;
    }).join("");
    scene.innerHTML = `<svg width="${width}" height="${height}" aria-hidden="true">${edges}</svg>${labels}${nodes}`;
    const pannable = width > viewport.clientWidth + 1 || height > viewport.clientHeight + 1;
    viewport.classList.toggle("pannable", pannable);
    if (pannable && center) {
      const anchor = selected?.id || this._state.attributes.border_router;
      const point = selected?.key ? { x: (pos.get(selected.a).x + pos.get(selected.b).x) / 2,
        y: (pos.get(selected.a).y + pos.get(selected.b).y) / 2 } : pos.get(anchor) || pos.values().next().value;
      viewport.scrollTo(point.x - viewport.clientWidth / 2, point.y - viewport.clientHeight / 2);
    }
  }

  _overview() {
    const nodes = [...this._devices.values()];
    const routers = nodes.filter((n) => n.router).length;
    const counts = LEVELS.map((name) => this._links.filter((l) => level(l.signal) === name).length);
    const issues = [...nodes.filter((n) => n.issue), ...this._links.filter((l) => l.issue)
      .sort((a, b) => Number(b.severe) - Number(a.severe) || weakest(a, b))];
    return `<div class="summary"><h2>Network overview</h2>
      <div class="stats">${[[routers, "Routers"], [nodes.length - routers, "End devices"], [this._links.length, "Links"]]
        .map(([count, name]) => `<div><strong>${count}</strong><small>${name}</small></div>`).join("")}</div>
      <h3>Signal strength</h3>
      <div class="distribution">${counts.map((count, i) => count ? `<i class="${LEVELS[i]}" style="flex:${count}"></i>` : "").join("")}</div>
      <div class="breakdown">${counts.map((count, i) => count || i !== 4 ? `<span><i class="${LEVELS[i]}"></i>${i === 4 ? "No RSSI" : LEVELS[i]} <b>${count}</b></span>` : "").join("")}</div>
      </div><div class="attention"><h2>Needs attention <span class="count">${issues.length}</span></h2>
      ${issues.map((item) => `<button class="alert" data-pick="${esc(item.id ?? item.key)}">
        <span class="${item.id || item.severe ? "poor" : "weak"}">${icon(item.id ? "access-point-off" : item.severe ? "alert-circle-outline" : "alert-outline")}</span>
        <span><b>${esc(item.name)}</b><small>${esc(item.issue)}</small></span>${icon("chevron-right")}</button>`).join("") ||
        `<div class="calm">${icon("information-outline")}${counts.slice(0, 4).some(Boolean) ? "No issues detected in this poll." : "No signal measurements reported."}</div>`}
      </div>`;
  }

  _routeList() {
    const devices = [...this._devices.values()].filter((n) => !n.border).sort(byName);
    return `<div class="detail"><h2>Routes to border router</h2>
      <small>Choose a device to compare paths in both directions. Estimates use link quality, not signal strength alone.</small>
      ${devices.map((n) => {
        const { best } = routeOptions(this._devices, n, false);
        const label = !best ? "Not enough data" : !n.router ? `Parent: ${this._devices.get(n.parent).name}`
          : best.direct ? "Direct" : `Via ${best.first.name}`;
        return `<button class="route-row" data-pick="${esc(n.id)}">${icon(n.icon)}
          <span><b>${esc(n.name)}</b><small>${esc(label)}</small></span>
          ${best?.total ? `<small>Cost ${best.total}</small>` : ""}${icon("chevron-right")}</button>`;
      }).join("")}</div>`;
  }

  _routeDetail(n) {
    const { options, path, best, reported } = this._route();
    const tie = best && best.total === options[1]?.total;
    const direct = n.router ? "Direct" : this._reverse ? "Direct to parent" : "Direct from parent";
    const note = !best ? reported === 0 ? "The router reports this destination as unreachable."
      : reported != null ? `Reported cost ${reported} does not match the available paths. Try refreshing.`
      : "Not enough routing data to trace this direction."
      : tie && best.direct ? "Direct and relayed paths tie. OpenThread prefers the direct link."
      : tie ? "Several relays tie for lowest cost. The estimate shows one possibility."
      : best.total ? "Lower total cost is preferred. LQ 3, 2 and 1 cost 1, 2 and 4 per hop."
      : "This device is attached directly to the border router.";
    return `<div class="device-title"><span class="glyph">${icon(n.icon)}</span><h2>${esc(n.name)}</h2></div>
      <div class="segments directions">${["To border router", "From border router"].map((label, i) =>
        `<button data-direction="${i}" aria-pressed="${this._reverse === !!i}">${label}</button>`).join("")}</div>
      ${path ? `<div class="path"><div><b>${path === best ? "Estimated path" : "Comparison path"}</b>
        ${path.total ? `<b>${path === best && reported != null ? "Reported cost" : "Cost"} ${path.total}</b>` : ""}</div>
        ${path.nodes.map((p) => esc(p.name)).join(" → ")}</div>` : ""}
      <small>${note}</small>
      ${options?.[0]?.first ? `<h3>Compare paths</h3>${options.map((p) =>
        `<button class="route-row" data-via="${esc(p.first.id)}" aria-pressed="${path === p}">
          ${icon(p.direct ? "arrow-right" : "routes")}<span><b>${p.direct ? direct : "Via " + esc(p.first.name)}</b>
          ${p === best || p.hint ? `<small>${[p === best && "Estimated", p.hint && "Matter relay"].filter(Boolean).join(" · ")}</small>` : ""}</span>
          <b>${p.direct ? "" : p.costs.filter(Boolean).join(" + ") + " = "}${p.total}</b></button>`
      ).join("")}` : ""}
      <small class="route-note">${!n.router && options?.[0]?.total ? "Costs exclude the child–parent link. " : ""}${options?.some((p) => p.hint)
        ? "Matter lists a possible relay, not necessarily the one in use. " : ""}Routes are estimates, not packet traces.</small>
      <button class="history" data-metric="signal">${icon("access-point")} Device details</button>`;
  }

  _detail() {
    const panel = this._el("aside");
    const item = this._selected();
    const y = panel.scrollTop;
    const routing = this._metric === "routes";
    panel.innerHTML = !item ? (routing ? this._routeList() : this._overview()) : `<div class="detail${routing ? " routing" : ""}">
      <div class="back"><button data-back>${icon("arrow-left")} ${routing ? "Routes" : this._previous ? "Device" : "Overview"}</button>
        <button data-close aria-label="Close details">${icon("close")}</button></div>
      ${routing ? this._routeDetail(item) : item.id ? this._device(item) : this._link(item)}</div>`;
    panel.scrollTop = y;
  }

  _history(entityId, text = "History") {
    return entityId ? `<button class="history" data-history="${esc(entityId)}">${icon("chart-timeline-variant")} ${text}</button>` : "";
  }

  _device(n) {
    const facts = [["Router ID", n.router_id], ["RLOC16", n.rloc16], ["Parent", this._devices.get(n.parent)?.name],
      ["Children", n.children], ["Vendor", n.vendor], ["Matter", n.matter], ["OTBR", n.otbr], ["Address", n.id]];
    return `<div class="device-title"><span class="glyph">${icon(n.icon)}</span><div><h2>${esc(n.name)}</h2>
      <small>${esc([n.kind, n.border && ROLE[n.role], n.area].filter(Boolean).join(" · "))}</small></div></div>
      ${n.issue ? `<div class="poor">${esc(n.issue)}</div>` : ""}
      <div class="actions">${n.deviceId ? `<a href="/config/devices/device/${encodeURIComponent(n.deviceId)}">${icon("open-in-new")} Device</a>` : ""}${this._history(n.sensor, "Signal history")}
        <button class="history" data-metric="routes">${icon("routes")} Routes</button></div>
      <dl>${facts.filter(([, v]) => v != null && v !== "").map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
      <h3>Connections · ${n.links.length}</h3>
      ${n.links.map((l) => `<button class="peer" data-pick="${esc(l.key)}">${esc(this._devices.get(peerOf(l, n.id)).name)}
        <b class="${level(l.signal)}">${fmt(l.signal, " dBm")}</b>${icon("chevron-right")}</button>`).join("")}`;
  }

  _link(l) {
    return `<h2>${esc(l.name)}</h2><small>${l.child ? "Parent and child" : "Router link"}</small>
      ${["a", "b"].map((side) => {
        const n = this._devices.get(l[side]);
        const rssi = l[`${side}_rssi`], lq = l[`${side}_lq`], err = l[`${side}_err`];
        return `<div class="direction">
          <button class="receiver" data-pick="${esc(n.id)}">${icon(n.icon)} ${esc(n.name)} ${icon("chevron-right")}</button>
          <small>Receiving from ${esc(this._devices.get(peerOf(l, n.id)).name)}</small>
          <div class="reading"><strong class="${level(rssi)}">${fmt(rssi, " dBm")}</strong>${this._history(l[`${side}_sensor`])}</div>
          ${this._bar(rssi)}<div class="metrics"><span>Link quality <b class="${level(lq, "quality")}">${fmt(lq, "/3")}</b></span>
            <span>Frame errors <b class="${level(err, "errors")}">${pct(err)}</b></span></div>
          ${rssi == null ? "<small>No RSSI reported in this direction.</small>" : ""}</div>`;
      }).join("")}
      ${!l.a_sensor && !l.b_sensor ? `<small>For history, enable “Signal sensor for every link direction” in the Thread Mesh options.</small>` : ""}`;
  }

  _controls() {
    const links = this._tab === "links";
    const values = {
      filter: links ? { all: "All links", issues: "Issues only", router: "Router links", child: "Child links" }
        : { all: "All devices", issues: "Issues only", router: "Routers", child: "End devices" },
      sort: links ? { weak: "Weakest first", strong: "Strongest first", errors: "Most errors", name: "Name" }
        : { name: "Name", area: "Area", weak: "Weakest first", links: "Most links" },
    };
    for (const [name, options] of Object.entries(values)) {
      const el = this._el(`[name="${name}"]`);
      el.innerHTML = Object.entries(options).map(([value, label]) => `<option value="${value}">${label}</option>`).join("");
      el.value = this._options[name];
    }
    this._el("input").value = this._options.query;
  }

  _bar(rssi) {
    const fill = rssi == null ? 0 : Math.max(4, Math.min(100, ((rssi + 100) / 60) * 100));
    return `<span class="track"><i class="${level(rssi)}" style="width:${fill}%"></i></span>`;
  }

  _rows() {
    const { query, filter, sort } = this._options;
    const q = query.trim().toLowerCase();
    const links = this._tab === "links";
    const matches = (n) => [n.name, n.area, n.id, n.rloc16, n.kind].some((v) => v?.toLowerCase().includes(q));
    const items = (links ? this._links : [...this._devices.values()]).filter((x) => {
      if (q && !(links ? matches(this._devices.get(x.a)) || matches(this._devices.get(x.b)) : matches(x))) return false;
      if (filter === "issues") return x.issue || (!links && x.links.some((l) => l.issue));
      if (filter === "all") return true;
      return (filter === "child") === (links ? x.child : !x.router);
    });
    items.sort({ weak: weakest, strong: (a, b) => (b.signal ?? -Infinity) - (a.signal ?? -Infinity), name: byName,
      area: (a, b) => (a.area ?? "").localeCompare(b.area ?? "") || byName(a, b),
      errors: (a, b) => (b.errors ?? -1) - (a.errors ?? -1), links: (a, b) => b.links.length - a.links.length }[sort]);
    for (const tab of this.shadowRoot.querySelectorAll("[data-tab]")) {
      const on = tab.dataset.tab === this._tab;
      tab.setAttribute("aria-pressed", on);
      const total = tab.dataset.tab === "links" ? this._links.length : this._devices.size;
      tab.querySelector("span").textContent = on && items.length !== total ? `${items.length}/${total}` : total;
    }
    const head = links ? ["Device A", "Device B", "At A · dBm", "At B · dBm", "Max errors"] : ["Device", "Role", "Area", "Signal · dBm", "Links"];
    this._el(".results").innerHTML = `<div class="row heading">${head.map((h) => `<span>${h}</span>`).join("")}</div>` +
      (items.map((x) => `<button class="row ${links ? "link" : "device"}${this._selected() === x ? " current" : ""}" data-pick="${esc(x.key ?? x.id)}">
        ${links ? this._linkRow(x) : this._deviceRow(x)}${icon("chevron-right")}</button>`).join("") ||
        `<div class="empty">No matching ${this._tab}.${q || filter !== "all" ? '<button class="outline" data-reset>Clear filters</button>' : ""}</div>`);
  }

  _name(n) {
    return `<span class="name">${icon(n.icon)}<b>${esc(n.name)}</b></span>`;
  }

  _strength(v, label) {
    return `<span class="strength"><small>${label}</small>${this._bar(v)}<b class="${level(v)}">${fmt(v)}</b></span>`;
  }

  _linkRow(l) {
    return `${this._name(this._devices.get(l.a))}<span class="pair">${icon(l.child ? "source-branch" : "swap-horizontal")}${this._name(this._devices.get(l.b))}</span>
      ${this._strength(l.a_rssi, "At A")}${this._strength(l.b_rssi, "At B")}
      <span class="last ${l.errors >= 20 ? "poor" : ""}"><small>Errors</small>${pct(l.errors)}</span>`;
  }

  _deviceRow(n) {
    return `${this._name(n)}<span class="role ${n.issue ? "poor" : ""}">${esc(n.issue || n.kind)}</span><span class="area">${esc(n.area || "—")}</span>
      ${this._strength(n.signal, "dBm")}<span class="last">${n.links.length}<small>links</small></span>`;
  }

  _select(key, back = false) {
    const current = this._selected();
    this._compare = null;
    if (this._metric === "routes") {
      if (key?.includes(":")) this._metric = "signal";
      else if (this._devices.get(key)?.border) key = null;
    }
    this._previous = !back && current?.id && key?.includes(":") ? current.id : null;
    this._selection = key === this._selection ? null : key;
    if (!this._selection) this._reverse = false;
    const panel = this._el("aside");
    const keyboard = this.shadowRoot.activeElement?.matches(":focus-visible");
    panel.scrollTop = 0;
    this._map(!!this._selection);
    this._detail();
    this._rows();
    if (this._selection) {
      const rect = panel.getBoundingClientRect();
      if (rect.top < 56 || rect.bottom > window.innerHeight) panel.scrollIntoView({ block: "start" });
      if (keyboard) this._el("[data-back]")?.focus({ preventScroll: true });
    } else if (this._origin) {
      const source = this._el(this._origin);
      if (keyboard) source?.focus({ preventScroll: true });
      source?.scrollIntoView({ block: "nearest" });
      this._origin = null;
    }
  }

  async _refresh() {
    if (this._pending) return;
    this._pending = true;
    this._header();
    this._el(".notice").textContent = "";
    try {
      await this._hass.callService("homeassistant", "update_entity", { entity_id: this._state.entity_id });
    } catch {
      if (this._el(".notice")) this._el(".notice").textContent = "Refresh failed. Check the border router and try again.";
    } finally {
      this._pending = false;
      if (this._el("header")) this._header();
    }
  }

  _click(event) {
    const el = event.target.closest("button, [data-pick]");
    if (!el) {
      if (event.target.closest(".scene")) this._select(null);
      return;
    }
    const d = el.dataset;
    if (d.pick) {
      if (!this._selection || !el.closest("aside")) {
        const parent = el.closest(".scene") ? ".scene" : el.closest("aside") ? "aside" : ".results";
        this._origin = `${parent} button[data-pick="${CSS.escape(d.pick)}"]`;
      }
      this._select(d.pick);
    }
    else if ("close" in d || "back" in d) this._select("back" in d ? this._previous : null, true);
    else if (d.metric || d.direction || d.via) {
      if (d.metric === "routes" && (this._selected()?.key || this._selected()?.border)) {
        this._selection = this._previous = null;
        this._rows();
      }
      if (d.metric) {
        this._metric = d.metric;
        this._reverse = false;
        this._el("aside").scrollTop = 0;
      }
      const compare = d.via && d.via !== this._compare && d.via !== this._route()?.best?.first?.id;
      this._compare = compare ? d.via : null;
      if (d.direction) this._reverse = d.direction === "1";
      this._map();
      this._detail();
      if (d.via || d.direction) {
        const selector = d.via ? `[data-via="${CSS.escape(d.via)}"]` : `[data-direction="${d.direction}"]`;
        this._el(selector)?.focus({ preventScroll: true });
      }
    } else if (d.zoom) {
      const viewport = this._el(".viewport");
      const x = (viewport.scrollLeft + viewport.clientWidth / 2) / viewport.scrollWidth;
      const y = (viewport.scrollTop + viewport.clientHeight / 2) / viewport.scrollHeight;
      this._zoom = d.zoom === "reset" ? 1 : this._zoom + (d.zoom === "in" ? 0.25 : -0.25);
      this._map(d.zoom === "reset");
      if (d.zoom !== "reset") viewport.scrollTo(x * viewport.scrollWidth - viewport.clientWidth / 2,
        y * viewport.scrollHeight - viewport.clientHeight / 2);
    } else if (d.tab || "reset" in d) {
      if (d.tab === this._tab) return;
      this._tab = d.tab || this._tab;
      this._options = { query: d.tab ? this._options.query : "", filter: "all", sort: this._tab === "links" ? "weak" : "name" };
      this._controls();
      this._rows();
    } else if (d.history) {
      this.dispatchEvent(new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId: d.history } }));
    } else if ("refresh" in d) this._refresh();
  }
}

const STYLE = `<style>
  :host {
    --paper: var(--ha-card-background, var(--card-background-color, #fff));
    --ink: color-mix(in srgb, var(--primary-text-color, #171e2b) 76%, #263f70);
    --muted: color-mix(in srgb, var(--secondary-text-color, #637084) 63%, #597197);
    --line: color-mix(in srgb, var(--ink) 12%, var(--paper));
    --soft: color-mix(in srgb, var(--ink) 4%, var(--paper));
    --accent: #355fdb; --wash: color-mix(in srgb, var(--accent) 9%, var(--paper));
    --field: color-mix(in srgb, #6b92ce 6%, var(--paper));
    --strong: #0ba679; --fair: #4286ed; --weak: #e89414; --poor: #e65361;
    --shadow: 0 2px 4px #2039630a, 0 5px 14px #2039630b;
    --mdc-icon-size: 18px; color-scheme: light;
  }
  :host([dark]) {
    color-scheme: dark; --accent: #98b7ff; --muted: #a0adc3;
    --strong: #3bd3a4; --fair: #77adff; --weak: #ffc060; --poor: #ff8591;
    --shadow: 0 4px 12px #0003;
  }
  * { box-sizing: border-box; }
  ha-card { display: block; color: var(--ink); overflow: hidden; }
  .wrap { container-type: inline-size; font-size: 14px; line-height: 1.4; font-variant-numeric: tabular-nums; }
  .strong { --tone: var(--strong); } .fair { --tone: var(--fair); } .weak { --tone: var(--weak); }
  .poor { --tone: var(--poor); } .unknown { --tone: var(--muted); }
  :is(.strong,.fair,.weak,.poor,.unknown) { color: color-mix(in srgb, var(--tone) 72%, var(--ink)); }
  ha-icon { display: inline-flex; align-items: center; justify-content: center; width: var(--mdc-icon-size); height: var(--mdc-icon-size); flex: none; }
  h1, h2, h3, b, strong { margin: 0; font-weight: 600; }
  h1 { font-size: 23px; letter-spacing: -.6px; line-height: 1.25; }
  h2 { font-size: 17px; letter-spacing: -.3px; }
  h3 { font-size: 13px; }
  small { display: block; font-size: 12px; color: var(--muted); }
  button, select, input, a { color: inherit; font: inherit; border: 0; padding: 0; background: none; min-width: 0; }
  button, select, a { cursor: pointer; }
  button, a { display: inline-flex; align-items: center; justify-content: center; gap: 7px; text-align: left; text-decoration: none; }
  button { border-radius: 8px; transition: background .15s, color .15s, opacity .15s, box-shadow .15s; }
  button:disabled { cursor: default; color: var(--muted); opacity: .52; }
  button:hover:not(:disabled), a:hover { color: var(--accent); background: var(--wash); }
  :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .empty { padding: 36px 20px; display: grid; justify-items: center; gap: 10px; color: var(--muted); text-align: center; }
  .outline, .choice, .search { display: inline-flex; align-items: center; border: 1px solid var(--line); border-radius: 9px; height: 37px; padding: 0 12px; gap: 8px; font-size: 13px; }
  .outline { font-weight: 500; }
  header { display: flex; align-items: center; gap: 14px; margin: 24px 26px 22px; }
  .brand, .glyph { display: inline-grid; flex-shrink: 0; place-items: center; border-radius: 11px; background: var(--wash); color: var(--accent); width: 38px; height: 38px; --mdc-icon-size: 22px; }
  .brand { width: 48px; height: 48px; border-radius: 14px; --mdc-icon-size: 30px; }
  .title { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .network, .updated { font-size: 13px; color: var(--muted); }
  .network { display: flex; align-items: center; gap: 7px; margin-top: 3px; }
  .network i, .legend i, .breakdown i { background: var(--tone); width: 8px; height: 8px; border-radius: 100%; flex: none; }
  .network i { width: 7px; height: 7px; background: var(--strong); box-shadow: 0 0 0 3px color-mix(in srgb, var(--strong) 10%, transparent); margin-left: 2px; }
  .refresh:disabled ha-icon { animation: spin 1.5s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg) } }
  .notice:not(:empty) { color: var(--poor); margin: 0 24px 12px; }
  main { display: grid; grid-template-columns: minmax(0, 1fr) clamp(332px, 30%, 400px); gap: 18px; margin: 0 24px; --map-h: clamp(536px, 45cqw, 610px); }
  .map, aside { border: 1px solid var(--line); border-radius: 16px; min-width: 0; height: var(--map-h); overflow: hidden; }
  .map { display: flex; flex-direction: column; background-color: var(--field);
    background-image: radial-gradient(circle, color-mix(in srgb, var(--accent) 16%, transparent) .85px, transparent 1px);
    background-size: 18px 18px; background-position: center; }
  .tools, .legend { display: flex; align-items: center; gap: 10px; }
  .tools { justify-content: space-between; padding: 16px 16px 3px; }
  .segments, .zoom { display: flex; gap: 2px; padding: 3px; background: var(--paper); border: 1px solid var(--line); border-radius: 11px; box-shadow: 0 2px 5px #162b5006; }
  .tools button { height: 32px; font-size: 13px; font-weight: 500; padding: 0 13px; color: var(--muted); }
  .segments button[aria-pressed=true], .route-row[aria-pressed=true] { color: var(--accent); background: var(--wash); }
  .route-color { --tone: var(--accent); pointer-events: none; }
  .badge.route-color { display: flex; align-items: center; justify-content: center; gap: 5px; color: var(--paper); background: var(--accent); }
  .badge.route-color b { font-size: 15px; line-height: 1; }
  .directions { margin: 12px 0; }
  .directions button { flex: 1; padding: 8px 2px; font-size: 12px; text-align: center; font-weight: 500; }
  .path { padding: 12px; border-radius: 10px; background: var(--wash); margin-bottom: 8px; font-size: 14px; }
  .path div { display: flex; justify-content: space-between; margin-bottom: 6px; color: var(--accent); font-size: 12px; }
  .routing h3, .route-note { margin: 12px 0 6px; }
  .routing .route-row { min-height: 36px; padding-block: 7px; }
  .route-row { width: 100%; gap: 10px; padding: 10px; font-size: 13px; }
  .route-row > span { flex: 1; min-width: 0; }
  .route-row > b { max-width: 46%; text-align: right; }
  .route-row ha-icon { color: var(--muted); }
  .detail > small + .route-row { margin-top: 12px; }
  .zoom button { padding: 0; width: 32px; color: var(--ink); }
  .legend { justify-content: center; gap: 8px 20px; padding: 14px 12px; color: var(--muted); font-size: 12px; background: var(--paper); border-top: 1px solid var(--line); flex-wrap: wrap; }
  .legend span, .breakdown span { display: inline-flex; align-items: center; gap: 6px; }
  .legend b { color: var(--ink); }
  .legend i { height: 3px; width: 16px; border-radius: 3px; }
  .child-key:before { content: ''; width: 18px; border-top: 2px dashed currentColor; }
  .viewport { flex: 1; min-height: 0; overflow: auto; scrollbar-width: thin; }
  .pannable { cursor: grab; } .pannable:active { cursor: grabbing; }
  .scene { position: relative; user-select: none; }
  [data-pick] { scroll-margin-block: 72px 16px; }
  .scene svg { display: block; }
  .edge { stroke: var(--tone); stroke-width: 2.8; fill: none; cursor: pointer; stroke-linecap: round; transition: opacity .15s; }
  .edge.child path:first-of-type { stroke-dasharray: 6 6; stroke-width: 2.2; }
  .edge .hit { stroke: transparent; stroke-width: 18; }
  .edge:is(:hover,.selected) path:first-of-type { stroke-width: 5; }
  .edge.dim:not(:hover) { opacity: .12; }
  .node.dim:not(:hover), .badge.dim:not(:hover) { opacity: .52; }
  .edge.highlight path:first-of-type { stroke-width: 5; }
  .node.highlight, .badge.highlight { box-shadow: 0 0 0 2px var(--tone, var(--accent)), var(--shadow); }
  .node, .badge { position: absolute; transform: translate(-50%, -50%); background: var(--paper); }
  .badge { height: 24px; min-width: 42px; font-size: 12px; font-weight: 650; padding: 0 8px; border-radius: 14px;
    border: 1px solid color-mix(in srgb, var(--tone) 40%, var(--paper)); box-shadow: 0 1px 3px #0d295112; }
  .badge:hover:not(:disabled) { background: var(--paper); box-shadow: 0 0 0 2px var(--tone); color: inherit; }
  .node { justify-content: flex-start; width: var(--node-w); padding: 10px; gap: 8px; border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--shadow); }
  .node:hover:not(:disabled), .node.selected { background: var(--paper); box-shadow: 0 0 0 2px var(--accent), var(--shadow); }
  .node.border { color: white; border-color: #3761d7; background: #3761d7; box-shadow: 0 4px 13px #294fc534, 0 0 0 6px #426efa14; }
  .node.border:hover:not(:disabled), .node.border.selected { background: #284ebe; color: white; }
  .border .glyph { color: #fff; background: #ffffff24; }
  .border small { color: #e2ebff; }
  .node .caption { min-width: 0; }
  .node b { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; font-size: 13.5px; line-height: 1.23; }
  .node small { margin-top: 2px; }
  .warning { border-radius: 50%; background: var(--paper); color: var(--poor); position: absolute; right: -5px; top: -6px; display: flex; }
  .compact .node { flex-direction: column; justify-content: center; text-align: center; gap: 2px; padding: 6px; min-height: 64px; border-radius: 11px; }
  .compact .node b { font-size: 12px; }
  .compact .glyph { background: none; height: 24px; }
  .compact .node small { display: none; }
  .compact .badge { font-size: 11.5px; min-width: 34px; height: 22px; padding: 0 5px; }
  aside { overflow-y: auto; scrollbar-width: thin; scrollbar-color: var(--line) transparent; scroll-margin-top: 72px; }
  .summary, .attention, .detail { padding: 20px; }
  .stats { display: grid; grid-template-columns: repeat(3, 1fr); margin: 16px 0 22px; }
  .stats div { text-align: center; border-right: 1px solid var(--line); }
  .stats div:last-child { border: none; }
  .stats strong { font-size: 26px; line-height: 1.2; letter-spacing: -.5px; }
  .stats small { margin-top: 3px; }
  .distribution, .track { display: flex; height: 8px; border-radius: 5px; gap: 3px; overflow: hidden; margin: 10px 0; }
  .distribution:empty, .track { background: var(--soft); }
  .distribution i, .track i { background: var(--tone); }
  .breakdown { font-size: 12px; color: var(--muted); display: flex; flex-wrap: wrap; justify-content: space-between; gap: 6px; text-transform: capitalize; }
  .breakdown b { color: var(--ink); }
  .attention { border-top: 1px solid var(--line); padding-bottom: 8px; }
  .attention h2 { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
  .count, .tabs span { font-size: 12px; background: var(--soft); border-radius: 7px; min-width: 22px; padding: 2px 6px; text-align: center; font-weight: 600; }
  .alert { display: grid; grid-template-columns: auto 1fr auto; width: calc(100% + 16px); margin: 0 -8px; padding: 13px 8px; gap: 10px; font-size: 13px; }
  .alert + .alert { border-top: 1px solid var(--line); border-radius: 0; }
  .alert b, .detail { overflow-wrap: anywhere; }
  .alert b { font-weight: 500; }
  .alert small { margin-top: 4px; }
  .alert span:first-child { display: grid; place-items: center; width: 32px; height: 32px; border-radius: 10px; background: color-mix(in srgb, var(--tone) 10%, transparent); }
  .alert > ha-icon, .row > ha-icon, .peer ha-icon, .receiver ha-icon:last-child { color: var(--muted); }
  .calm { display: flex; gap: 8px; margin-top: 15px; font-size: 13px; color: var(--muted); }
  .detail h2 + small { margin-top: 4px; }
  .back, .actions, .reading, .metrics, .device-title { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .back { margin: -6px -6px 14px; }
  .back button, .history, .actions a { padding: 6px; font-size: 13px; color: var(--accent); font-weight: 500; }
  .back button:last-child { color: var(--muted); }
  .device-title { justify-content: flex-start; gap: 12px; }
  .actions { justify-content: flex-start; flex-wrap: wrap; margin: 10px -6px; }
  dl { display: grid; grid-template-columns: auto 1fr; font-size: 13px; gap: 6px 10px; border-block: 1px solid var(--line); padding: 14px 0; margin: 10px 0 16px; }
  dt { color: var(--muted); } dd { margin: 0; text-align: right; }
  .peer, .receiver { justify-content: flex-start; width: 100%; font-size: 13px; padding: 9px 0; }
  .peer b, .receiver ha-icon:last-child { margin-left: auto; white-space: nowrap; }
  .direction { margin-top: 15px; border: 1px solid var(--line); border-radius: 12px; padding: 14px; }
  .direction + small, .direction small:last-child { margin-top: 10px; }
  .receiver { font-size: 14px; font-weight: 600; padding: 0; margin-bottom: 3px; }
  .reading { margin: 14px 0 5px; }
  .reading strong { font-size: 19px; }
  .track { height: 6px; margin: 6px 0; }
  .track i { border-radius: 5px; }
  .metrics { font-size: 12px; color: var(--muted); margin-top: 12px; }
  .metrics b { margin-left: 3px; }
  .table { margin: 18px 24px 24px; }
  .toolbar, .tabs, .controls { display: flex; align-items: center; gap: 10px; }
  .toolbar { justify-content: space-between; flex-wrap: wrap; border-bottom: 1px solid var(--line); }
  .tabs { gap: 18px; }
  .tabs button { padding: 14px 4px; border-radius: 0; font-size: 15px; font-weight: 500; color: var(--muted); border-bottom: 2px solid transparent; }
  .tabs button[aria-pressed=true] { color: var(--accent); border-color: var(--accent); }
  .tabs button[aria-pressed=true] span { background: var(--wash); }
  .choice, .search { position: relative; color: var(--muted); }
  .search { padding: 0 10px; }
  .search input { width: 150px; color: var(--ink); }
  input::placeholder { color: var(--muted); opacity: 1; }
  .choice { padding: 0; }
  .choice ha-icon { position: absolute; pointer-events: none; left: 10px; }
  .choice ha-icon:last-child { left: auto; right: 8px; --mdc-icon-size: 16px; }
  select { appearance: none; padding: 0 28px 0 35px; color: var(--ink); height: 100%; field-sizing: content; }
  option { background: var(--paper); color: var(--ink); }
  .controls label:focus-within { border-color: var(--accent); }
  .controls :focus { outline: none; }
  .row { width: 100%; display: grid; grid-template-columns: 1.2fr 1.35fr 1fr 1fr .65fr 18px; column-gap: clamp(14px, 2.7cqw, 52px); align-items: center;
    font-size: 13.5px; padding: 15px 12px; border-bottom: 1px solid var(--line); border-radius: 0; }
  .row > * { min-width: 0; overflow-wrap: anywhere; }
  .row.current, .row.highlight { background: var(--wash); }
  .heading { color: var(--muted); font-size: 12px; font-weight: 500; padding-block: 11px; background: var(--soft); }
  .name, .pair, .strength, .last { display: flex; align-items: center; gap: 9px; }
  .name b { font-weight: 500; }
  .name ha-icon, .pair > ha-icon { color: var(--muted); }
  .pair { position: relative; }
  .pair > ha-icon { position: absolute; right: calc(100% + 1.4cqw); --mdc-icon-size: 16px; }
  .strength .track { flex: 1; }
  .strength b { min-width: 32px; text-align: right; }
  .row small { display: none; }
  @container (max-width: 1040px) {
    main { margin: 0 16px; gap: 14px; grid-template-columns: minmax(0, 1fr) 312px; --map-h: 570px; }
    header { margin: 18px; } .table { margin: 14px 16px; }
    .summary, .detail, .attention { padding: 16px; }
    .legend { gap: 6px 12px; }
    .tools button { padding: 0 9px; } .zoom button { padding: 0; }
    .search input { width: 114px; }
    .row { column-gap: 20px; font-size: 13px; }
  }
  @container (max-width: 895px) {
    main { grid-template-columns: minmax(0, 1fr); --map-h: 530px; }
    aside { height: auto; }
    .summary { display: grid; grid-template-columns: 1fr 1fr; gap: 0 24px; align-items: center; }
    .summary h2, .summary .stats { grid-column: 1; }
    .summary h3 { grid-column: 2; grid-row: 1; }
    .summary .stats { margin: 12px 0 0; grid-row: 2 / 4; }
    .attention { padding-bottom: 6px; }
    .controls { width: 100%; margin-bottom: 12px; }
    .search, .search input { flex: 1; }
    .row { grid-template-columns: 1.3fr 1.3fr 1fr 1fr .75fr 16px; gap: 14px; padding-inline: 6px; }
    .row .pair > ha-icon { display: none; }
  }
  @container (max-width: 670px) {
    header { margin: 16px 14px; gap: 10px; }
    .brand { width: 40px; height: 40px; border-radius: 11px; --mdc-icon-size: 25px; }
    h1 { font-size: 19px; } h2 { font-size: 16px; }
    .updated, .network { font-size: 12px; }
    .refresh { padding: 0; width: 36px; height: 36px; }
    .refresh span, .updated > span { display: none; }
    main { margin: 0 10px; gap: 12px; --map-h: 594px; }
    .map, aside { border-radius: 13px; }
    .tools { padding: 10px 10px 2px; gap: 4px; }
    .tools .segments ha-icon { display: none; }
    .tools .segments button { padding-inline: clamp(4px, 1.5cqw, 8px); }
    .tools button { font-size: 12px; }
    .legend { gap: 5px 10px; font-size: 11.5px; padding: 11px 6px; }
    .legend i { width: 9px; }
    .legend span { gap: 4px; }
    .legend .child-key { display: none; }
    .summary { display: block; }
    .summary .stats { margin: 12px 0 16px; }
    .table { margin-inline: 12px; }
    .controls { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
    .controls .search { grid-column: 1 / -1; }
    .choice select { width: 100%; }
    .heading { display: none; }
    .row { grid-template-columns: 1fr 1fr auto; gap: 12px; padding: 14px 4px; }
    .row .name, .row .pair { align-self: start; gap: 5px; }
    .row .pair > ha-icon { display: flex; right: calc(100% + 4px); }
    .row .pair { margin-left: 9px; }
    .row > ha-icon { grid-area: 1 / 3; justify-self: end; }
    .row small { display: block; font-size: 11px; }
    .row .last { flex-direction: column; gap: 0; align-items: flex-end; font-size: 12px; }
    .row .strength { gap: 4px; font-size: 12px; }
    .link .strength small { display: none; }
    .link .strength::after { content: 'dBm'; font-size: 10px; color: var(--muted); }
    .row .strength b { min-width: 26px; }
    .row.device .name { grid-column: 1 / 3; }
    .row.device .area { grid-column: 2; }
    .row.device .last { grid-area: 2 / 3; }
    .row.device .strength { grid-column: 1 / 3; }
  }
  @container (max-width: 380px) {
    .tools .segments button { padding-inline: 4px; }
    .tools { padding-inline: 5px; }
    .segments, .zoom { gap: 0; padding: 2px; }
    .zoom button { width: 27px; padding: 0; }
    .legend { gap: 4px 7px; font-size: 11px; }
    .choice { font-size: 12px; }
    .updated { max-width: 65px; text-align: right; }
    .breakdown { font-size: 11px; }
  }
  @container (max-width: 330px) {
    .brand, .choice ha-icon:first-child, .row .name ha-icon { display: none; }
    .tools .segments button { padding-inline: 3px; font-size: 11.5px; } .zoom button { padding: 0; width: 24px; }
    .choice select { padding-left: 9px; }
  }
  @media (prefers-reduced-motion: reduce) { * { transition: none !important; animation: none !important; } }
</style>`;

if (!customElements.get("thread-mesh-card")) {
  customElements.define("thread-mesh-card", ThreadMeshCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "thread-mesh-card", name: "Thread Mesh",
    description: "Interactive Thread topology, device diagnostics and directional link history.",
  });
}
