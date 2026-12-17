// Thread Mesh card: network summary, interactive mesh map, device details, and links.
const ROLE = {
  leader: "Leader", router: "Router", reed: "REED", end_device: "End device",
  sleepy: "Sleepy", detached: "Detached", unknown: "Unknown",
};
const BAD_ERR = 20;

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const clip = (s, n) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

function level(rssi, lq) {
  if (rssi != null) {
    if (rssi >= -70) return "good";
    if (rssi >= -80) return "fair";
    if (rssi >= -88) return "weak";
    return "bad";
  }
  return { 3: "good", 2: "fair", 1: "weak", 0: "bad" }[lq] ?? "none";
}

const LEVEL_TEXT = { good: "Good", fair: "Fair", weak: "Weak", bad: "Poor", none: "No data" };

class ThreadMeshCard extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._key = null;
    this._sel = null;
    this._filter = "all";
  }

  static getStubConfig() {
    return {};
  }

  getCardSize() {
    return 10;
  }

  getGridOptions() {
    return { columns: "full", min_columns: 6 };
  }

  set hass(hass) {
    this._hass = hass;
    const state = this._config.entity
      ? hass.states[this._config.entity]
      : Object.values(hass.states).find(
        (s) => s.entity_id.startsWith("sensor.") && Array.isArray(s.attributes.nodes)
          && Array.isArray(s.attributes.links),
      );
    const key = state ? `${state.entity_id}:${state.last_updated}` : "none";
    if (key === this._key) return;
    this._key = key;
    this._state = state;
    this._prepare();
    this._render();
  }

  // ---------- data ----------

  _prepare() {
    if (!this._state) return;
    const hass = this._hass;
    const { nodes, links, border_router: br } = this._state.attributes;
    const byId = {};
    for (const n of nodes) {
      const dev = n.device_id && hass.devices?.[n.device_id];
      const area = dev?.area_id && hass.areas?.[dev.area_id]?.name;
      byId[n.id] = {
        ...n,
        br: n.border_router || n.id === br,
        router: n.router_id != null || ["router", "leader"].includes(n.role),
        area: area || null,
        links: [],
      };
    }
    const ls = links.map((l, i) => {
      const values = [l.a_rssi, l.b_rssi].filter((v) => v != null);
      const errs = [l.a_err, l.b_err].filter((v) => v != null);
      const link = {
        ...l,
        key: `l${i}`,
        worst: values.length ? Math.min(...values) : null,
        err: errs.length ? Math.max(...errs) : null,
      };
      link.level = level(link.worst, Math.min(l.a_lq ?? 3, l.b_lq ?? 3));
      link.issue = ["weak", "bad"].includes(link.level) || (link.err ?? 0) >= BAD_ERR;
      for (const end of [l.a, l.b]) {
        if (!byId[end]) {
          byId[end] = { id: end, name: `Thread ${end.slice(-4)}`, role: "unknown", links: [] };
        }
        byId[end].links.push(link);
      }
      return link;
    });
    for (const n of Object.values(byId)) {
      n.issue = (n.matter && !["ok", "offline"].includes(n.matter) && n.otbr !== "ok")
        || n.matter === "offline"
        || (n.router && n.otbr !== "ok" && n.matter !== "ok");
    }
    this._byId = byId;
    this._links = ls;
    this._layout();
  }

  _name(id) {
    return this._byId[id]?.name ?? `Thread ${id.slice(-4)}`;
  }

  _layout() {
    const nodes = Object.values(this._byId);
    const routers = nodes.filter((n) => n.router)
      .sort((a, b) => b.br - a.br || (a.router_id ?? 99) - (b.router_id ?? 99));
    const pos = {};
    const n = routers.length;
    const R = n <= 1 ? 0 : Math.max(150, n * 30);
    routers.forEach((r, i) => {
      const a = -Math.PI / 2 + (2 * Math.PI * i) / Math.max(n, 1);
      pos[r.id] = { x: R * Math.cos(a), y: R * Math.sin(a), a };
    });
    const kids = {};
    for (const c of nodes) {
      if (!c.router && c.parent && pos[c.parent]) (kids[c.parent] ||= []).push(c);
    }
    for (const [pid, list] of Object.entries(kids)) {
      const p = pos[pid];
      list.sort((x, y) => x.name.localeCompare(y.name));
      const step = n <= 1 ? (2 * Math.PI) / list.length : Math.min(1.0, 3.2 / list.length);
      const dist = 115 + Math.max(0, list.length - 4) * 10;
      list.forEach((c, j) => {
        const a = (n <= 1 ? Math.PI / 2 : p.a) + (j - (list.length - 1) / 2) * step;
        pos[c.id] = { x: p.x + dist * Math.cos(a), y: p.y + dist * Math.sin(a) };
      });
    }
    const loose = nodes.filter((x) => !pos[x.id]);
    const ys = Object.values(pos).map((p) => p.y);
    const bottom = (ys.length ? Math.max(...ys) : 0) + 110;
    loose.forEach((x, i) => {
      pos[x.id] = { x: (i - (loose.length - 1) / 2) * 120, y: bottom };
    });
    const xs = Object.values(pos).map((p) => p.x);
    const ys2 = Object.values(pos).map((p) => p.y);
    const pad = 70;
    this._box = xs.length
      ? [Math.min(...xs) - pad - 20, Math.min(...ys2) - pad, Math.max(...xs) - Math.min(...xs) + 2 * pad + 40,
        Math.max(...ys2) - Math.min(...ys2) + 2 * pad + 20]
      : [-100, -100, 200, 200];
    this._pos = pos;
  }

  // ---------- render ----------

  _render() {
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" });
      this.shadowRoot.addEventListener("click", (e) => this._click(e));
      this.shadowRoot.addEventListener("mouseover", (e) => this._hover(e, true));
      this.shadowRoot.addEventListener("mouseout", (e) => this._hover(e, false));
    }
    if (!this._state) {
      this.shadowRoot.innerHTML = `${STYLE}<ha-card><div class="empty">No Thread Mesh sensor found. Add the Thread Mesh integration first.</div></ha-card>`;
      return;
    }
    this.shadowRoot.innerHTML = `${STYLE}<ha-card><div class="wrap">${this._header()}
      <div class="main">
        <div class="map">${this._svg()}${this._legend()}</div>
        <aside class="detail">${this._detail()}</aside>
      </div>
      ${this._list()}
    </div></ha-card>`;
  }

  _header() {
    const nodes = Object.values(this._byId);
    const routers = nodes.filter((n) => n.router).length;
    const ends = nodes.length - routers;
    const measured = this._links.filter((l) => l.worst != null);
    const worst = measured.sort((a, b) => a.worst - b.worst)[0];
    const issues = this._links.filter((l) => l.issue).length + nodes.filter((n) => n.issue).length;
    const { network, updated } = this._state.attributes;
    const age = updated ? Math.max(0, Math.round((Date.now() / 1000 - updated) / 60)) : null;
    const ago = age == null ? "" : age === 0 ? "just now" : `${age} min ago`;
    return `<div class="head">
      <div class="title">
        <div class="h">${esc(this._config.title ?? "Thread mesh")}</div>
        <div class="sub">${esc(network ?? "")}${network && ago ? " · " : ""}${ago ? `updated ${ago}` : ""}</div>
      </div>
      <div class="stats">
        <div class="stat"><b>${routers}</b><span>routers</span></div>
        <div class="stat"><b>${ends}</b><span>end devices</span></div>
        <div class="stat"><b>${this._links.length}</b><span>links</span></div>
        <div class="stat ${worst ? worst.level : ""}" ${worst ? `data-link="${worst.key}"` : ""}>
          <b>${worst ? worst.worst : "–"}<small> dBm</small></b><span>weakest link</span></div>
        <div class="stat ${issues ? "bad" : "good"}"><b>${issues}</b><span>${issues === 1 ? "issue" : "issues"}</span></div>
      </div>
    </div>`;
  }

  _focus() {
    const sel = this._sel;
    if (!sel) return null;
    if (sel.node) {
      const ids = new Set([sel.node]);
      const keys = new Set();
      for (const l of this._byId[sel.node]?.links ?? []) {
        ids.add(l.a); ids.add(l.b); keys.add(l.key);
      }
      return { ids, keys };
    }
    const l = this._links.find((x) => x.key === sel.link);
    return l ? { ids: new Set([l.a, l.b]), keys: new Set([l.key]) } : null;
  }

  _svg() {
    const pos = this._pos;
    const focus = this._focus();
    const dim = (on) => (focus && !on ? " dim" : "");
    let edges = "";
    let labels = "";
    const order = [...this._links].sort((a, b) => b.child - a.child);
    for (const l of order) {
      const p = pos[l.a];
      const q = pos[l.b];
      if (!p || !q) continue;
      const on = focus?.keys.has(l.key);
      edges += `<line class="edge ${l.level}${l.child ? " child" : ""}${dim(on)}${on ? " on" : ""}"
        data-link="${l.key}" x1="${p.x}" y1="${p.y}" x2="${q.x}" y2="${q.y}"/>
        <line class="hit" data-link="${l.key}" x1="${p.x}" y1="${p.y}" x2="${q.x}" y2="${q.y}"/>`;
      if (!l.child && l.worst != null && this._links.length <= 40) {
        const t = 0.36;
        const x = p.x + (q.x - p.x) * t;
        const y = p.y + (q.y - p.y) * t;
        labels += `<g class="elabel${dim(on)}" data-link="${l.key}" transform="translate(${x},${y})">
          <rect x="-17" y="-9" width="34" height="18" rx="9"/><text class="${l.level}" dy="4">${l.worst}</text></g>`;
      }
    }
    let nodes = "";
    for (const n of Object.values(this._byId)) {
      const p = pos[n.id];
      const on = !focus || focus.ids.has(n.id);
      const sel = this._sel?.node === n.id;
      const r = n.br ? 22 : n.router ? 17 : 9;
      const cls = `node${n.br ? " br" : n.router ? " router" : n.role === "sleepy" ? " sleepy" : " end"}${
        sel ? " sel" : ""}${on ? "" : " dim"}`;
      const inner = n.router
        ? `<text class="rid" dy="4">${n.br ? "BR" : n.router_id ?? ""}</text>` : "";
      const warn = n.issue ? `<circle class="warn" cx="${r * 0.72}" cy="${-r * 0.72}" r="4.5"/>` : "";
      const sub = n.area || (n.router ? ROLE[n.role] : "");
      nodes += `<g class="${cls}" data-node="${esc(n.id)}" transform="translate(${p.x},${p.y})">
        <title>${esc(n.name)}</title>
        ${sel ? `<circle class="halo" r="${r + 7}"/>` : ""}
        <circle class="dot" r="${r}"/>${inner}${warn}
        <text class="label" y="${r + 15}">${esc(clip(n.name, n.router ? 24 : 15))}</text>
        ${sub ? `<text class="area" y="${r + 28}">${esc(clip(sub, n.router ? 24 : 16))}</text>` : ""}
      </g>`;
    }
    return `<svg viewBox="${this._box.join(" ")}" preserveAspectRatio="xMidYMid meet">
      <g>${edges}</g><g>${labels}</g><g>${nodes}</g></svg>`;
  }

  _legend() {
    return `<div class="legend">
      <span><i class="sw good"></i>≥ −70</span><span><i class="sw fair"></i>−71…−80</span>
      <span><i class="sw weak"></i>−81…−88</span><span><i class="sw bad"></i>&lt; −88 dBm</span>
      <span class="sep"></span>
      <span><i class="shape br"></i>Border router</span><span><i class="shape router"></i>Router</span>
      <span><i class="shape sleepy"></i>Sleepy</span>
    </div>`;
  }

  _meter(label, rssi, lq, err) {
    const lv = level(rssi, lq);
    const pct = rssi == null ? 0 : Math.max(4, Math.min(100, ((rssi + 100) / 60) * 100));
    const extra = [lq != null ? `LQ ${lq}` : null, err != null ? `${err}% err` : null]
      .filter(Boolean).join(" · ");
    return `<div class="meter">
      <div class="mlabel">${label}</div>
      <div class="bar"><i class="${lv}" style="width:${pct}%"></i></div>
      <div class="mval ${lv}">${rssi ?? "–"}</div>
      <div class="mextra${(err ?? 0) >= BAD_ERR ? " hot" : ""}">${extra}</div>
    </div>`;
  }

  _linkBody(l, from, short) {
    const a = from && l.b === from ? l.b : l.a;
    const b = a === l.a ? l.b : l.a;
    const side = (x) => (x === l.a ? [l.a_rssi, l.a_lq, l.a_err] : [l.b_rssi, l.b_lq, l.b_err]);
    const label = (x) => (short ? `at ${esc(clip(this._name(x), 18))}` : `${esc(clip(this._name(x), 20))} hears`);
    return this._meter(label(a), ...side(a)) + this._meter(label(b), ...side(b));
  }

  _detail() {
    const sel = this._sel;
    if (sel?.node && this._byId[sel.node]) return this._nodeDetail(this._byId[sel.node]);
    const link = sel?.link && this._links.find((l) => l.key === sel.link);
    if (link) {
      return `<div class="dhead"><div>
          <div class="dname">${esc(this._name(link.a))} <span class="arrow">⇄</span> ${esc(this._name(link.b))}</div>
          <div class="dsub">${link.child ? "Parent and child" : "Router link"} · <span class="${link.level}">${LEVEL_TEXT[link.level]}</span></div>
        </div><button class="x" data-clear>✕</button></div>
        ${this._linkBody(link, null, true)}`;
    }
    const issues = [
      ...Object.values(this._byId).filter((n) => n.issue).map((n) => ({
        html: `<b>${esc(n.name)}</b> ${n.matter === "offline" ? "is offline" : "did not answer"}`,
        attr: `data-node="${esc(n.id)}"`,
      })),
      ...this._links.filter((l) => l.issue).sort((a, b) => (a.worst ?? 0) - (b.worst ?? 0)).map((l) => ({
        html: `<b>${esc(this._name(l.a))}</b> ⇄ <b>${esc(this._name(l.b))}</b>
          <span class="${l.level}">${l.worst ?? "–"} dBm</span>${(l.err ?? 0) >= BAD_ERR ? ` · <span class="hot">${l.err}% err</span>` : ""}`,
        attr: `data-link="${l.key}"`,
      })),
    ];
    return `<div class="dname">Overview</div>
      <div class="dsub">Select a device or link on the map for details.</div>
      <div class="section">${issues.length ? "Needs attention" : "All links look healthy"}</div>
      ${issues.map((i) => `<div class="issue" ${i.attr}>${i.html}</div>`).join("")}`;
  }

  _nodeDetail(n) {
    const kind = n.br ? "Border router" : ROLE[n.role] ?? n.role;
    const facts = [
      ["Router ID", n.router_id],
      ["RLOC16", n.rloc16],
      ["Parent", n.parent ? this._name(n.parent) : null],
      ["Children", n.children],
      ["Vendor", n.vendor],
      ["Matter", n.matter],
      ["Ext. address", n.id],
    ].filter(([, v]) => v != null && v !== "");
    const links = [...n.links].sort((a, b) => a.child - b.child || (a.worst ?? 0) - (b.worst ?? 0));
    return `<div class="dhead"><div>
        <div class="dname">${esc(n.name)}</div>
        <div class="dsub">${esc(kind)}${n.area ? ` · ${esc(n.area)}` : ""}</div>
      </div><button class="x" data-clear>✕</button></div>
      <dl>${facts.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
      ${n.device_id ? `<a class="open" href="/config/devices/device/${esc(n.device_id)}">Open device</a>` : ""}
      <div class="section">Links</div>
      ${links.map((l) => {
        const peer = l.a === n.id ? l.b : l.a;
        return `<div class="dlink" data-link="${l.key}"><div class="dpeer">${l.child ? "↳" : "⇄"} ${esc(this._name(peer))}</div>
          ${this._linkBody(l, n.id, true)}</div>`;
      }).join("") || `<div class="dsub">No links reported.</div>`}`;
  }

  _list() {
    const f = this._filter;
    const rows = this._links
      .filter((l) => f === "all" || (f === "child" ? l.child : !l.child))
      .sort((a, b) => (a.worst ?? 1) - (b.worst ?? 1));
    const focus = this._focus();
    const chip = (id, text) => `<button class="chip${f === id ? " on" : ""}" data-filter="${id}">${text}</button>`;
    return `<div class="list">
      <div class="lhead"><div class="section">Links · weakest first</div>
        <div class="chips">${chip("all", "All")}${chip("router", "Routers")}${chip("child", "Children")}</div></div>
      ${rows.map((l) => `<div class="row${focus && !focus.keys.has(l.key) ? " dim" : ""}" data-link="${l.key}">
        <div class="pair"><i class="dotlv ${l.level}"></i>
          <span>${esc(this._name(l.a))}</span><span class="arrow">${l.child ? "→" : "⇄"}</span><span>${esc(this._name(l.b))}</span></div>
        ${this._linkBody(l, null, true)}
      </div>`).join("")}
    </div>`;
  }

  // ---------- interaction ----------

  _click(e) {
    const t = e.composedPath().find((el) => el instanceof Element && el.dataset
      && ("node" in el.dataset || "link" in el.dataset || "clear" in el.dataset || "filter" in el.dataset));
    if (!t) {
      if (e.composedPath().some((el) => el.tagName === "svg")) {
        this._sel = null;
        this._render();
      }
      return;
    }
    if ("filter" in t.dataset) this._filter = t.dataset.filter;
    else if ("clear" in t.dataset) this._sel = null;
    else if ("node" in t.dataset) this._sel = this._sel?.node === t.dataset.node ? null : { node: t.dataset.node };
    else this._sel = this._sel?.link === t.dataset.link ? null : { link: t.dataset.link };
    this._render();
  }

  _hover(e, on) {
    const g = e.composedPath().find((el) => el instanceof Element && el.dataset?.link);
    if (!g) return;
    for (const el of this.shadowRoot.querySelectorAll(`[data-link="${g.dataset.link}"]`)) {
      el.classList.toggle("hover", on);
    }
  }
}

const STYLE = `<style>
  :host {
    --good: var(--success-color, #43a047);
    --fair: #c9a400;
    --weak: var(--warning-color, #ef8a00);
    --bad: var(--error-color, #db4437);
    --none: var(--disabled-text-color, #9e9e9e);
    --muted: var(--secondary-text-color);
    --line: var(--divider-color, rgba(127,127,127,.2));
    --soft: color-mix(in srgb, var(--primary-text-color) 5%, transparent);
  }
  ha-card { display: block; overflow: hidden; }
  .wrap { container-type: inline-size; }
  .empty { padding: 24px; color: var(--muted); }
  .good { color: var(--good); } .fair { color: var(--fair); } .weak { color: var(--weak); }
  .bad { color: var(--bad); } .none { color: var(--none); } .hot { color: var(--bad); }

  .head { display: flex; flex-wrap: wrap; gap: 16px; align-items: center; justify-content: space-between;
    padding: 20px 20px 16px; border-bottom: 1px solid var(--line); }
  .h { font-size: 20px; font-weight: 500; }
  .sub { color: var(--muted); font-size: 13px; margin-top: 2px; }
  .stats { display: flex; gap: 8px; flex-wrap: wrap; }
  .stat { background: var(--soft); border-radius: 12px; padding: 8px 14px; min-width: 64px; }
  .stat[data-link] { cursor: pointer; }
  .stat b { display: block; font-size: 20px; font-weight: 600; color: var(--primary-text-color); }
  .stat.good b, .stat.fair b, .stat.weak b, .stat.bad b { color: inherit; }
  .stat small { font-size: 12px; font-weight: 400; }
  .stat span { font-size: 12px; color: var(--muted); }

  .main { display: grid; grid-template-columns: minmax(0, 1fr) 340px; border-bottom: 1px solid var(--line); }
  .map { position: relative; min-height: 380px; padding: 8px; }
  svg { width: 100%; height: auto; max-height: 560px; display: block; user-select: none; }
  .detail { border-left: 1px solid var(--line); padding: 18px; overflow: auto; max-height: 600px; }

  .edge { stroke-width: 3.5; stroke-linecap: round; transition: opacity .15s, stroke-width .15s; }
  .edge.child { stroke-width: 2; stroke-dasharray: 5 5; }
  .edge.good { stroke: var(--good); } .edge.fair { stroke: var(--fair); } .edge.weak { stroke: var(--weak); }
  .edge.bad { stroke: var(--bad); } .edge.none { stroke: var(--none); }
  .edge.on, .edge.hover { stroke-width: 6; } .edge.child.on, .edge.child.hover { stroke-width: 3.5; }
  .hit { stroke: transparent; stroke-width: 16; cursor: pointer; }
  .elabel { cursor: pointer; transition: opacity .15s; }
  .elabel rect { fill: var(--card-background-color, #fff); stroke: var(--line); }
  .elabel text { font-size: 11px; font-weight: 600; text-anchor: middle; fill: currentColor; }
  .node { cursor: pointer; transition: opacity .15s; }
  .node .dot { fill: var(--card-background-color, #fff); stroke: var(--primary-color); stroke-width: 2.5; }
  .node.br .dot { fill: var(--primary-color); }
  .node.router .dot { fill: color-mix(in srgb, var(--primary-color) 18%, var(--card-background-color, #fff)); }
  .node.sleepy .dot { stroke-dasharray: 3 2.5; stroke: var(--muted); }
  .node.end .dot { stroke: var(--muted); }
  .node:hover .dot { stroke-width: 4; }
  .node .halo { fill: none; stroke: var(--primary-color); stroke-width: 2; opacity: .35; }
  .node .rid { font-size: 11px; font-weight: 700; text-anchor: middle; fill: var(--primary-text-color); }
  .node.br .rid { fill: var(--text-primary-color, #fff); }
  .node .warn { fill: var(--bad); stroke: var(--card-background-color, #fff); stroke-width: 2; }
  .node text.label, .node text.area { text-anchor: middle; paint-order: stroke; stroke: var(--card-background-color, #fff);
    stroke-width: 4px; stroke-linejoin: round; }
  .node text.label { font-size: 12.5px; font-weight: 500; fill: var(--primary-text-color); }
  .node text.area { font-size: 10.5px; fill: var(--muted); }
  .dim { opacity: .18; }

  .legend { display: flex; flex-wrap: wrap; gap: 4px 14px; justify-content: center; font-size: 11.5px;
    color: var(--muted); padding: 4px 8px 8px; }
  .legend span { display: inline-flex; align-items: center; gap: 5px; }
  .legend .sep { width: 1px; height: 12px; background: var(--line); }
  .sw { width: 14px; height: 4px; border-radius: 2px; display: inline-block; }
  .sw.good { background: var(--good); } .sw.fair { background: var(--fair); }
  .sw.weak { background: var(--weak); } .sw.bad { background: var(--bad); }
  .shape { width: 10px; height: 10px; border-radius: 50%; display: inline-block; border: 2px solid var(--primary-color); }
  .shape.br { background: var(--primary-color); }
  .shape.router { background: color-mix(in srgb, var(--primary-color) 18%, transparent); }
  .shape.sleepy { width: 7px; height: 7px; border: 2px dashed var(--muted); }

  .dhead { display: flex; justify-content: space-between; gap: 8px; align-items: flex-start; }
  .dname { font-size: 16px; font-weight: 600; }
  .dsub { color: var(--muted); font-size: 13px; margin: 2px 0 10px; }
  .arrow { color: var(--muted); font-weight: 400; }
  .x { border: 0; background: var(--soft); color: var(--muted); border-radius: 50%; width: 28px; height: 28px;
    cursor: pointer; flex: none; }
  dl { display: grid; grid-template-columns: auto 1fr; gap: 4px 12px; margin: 8px 0 12px; font-size: 13px; }
  dt { color: var(--muted); } dd { margin: 0; word-break: break-all; }
  .open { display: inline-block; font-size: 13px; color: var(--primary-color); text-decoration: none; margin-bottom: 4px; }
  .section { font-size: 12px; font-weight: 600; letter-spacing: .04em; text-transform: uppercase; color: var(--muted);
    margin: 14px 0 8px; }
  .issue { padding: 8px 10px; border-radius: 8px; background: var(--soft); margin-bottom: 6px; font-size: 13px;
    cursor: pointer; }
  .issue:hover, .dlink:hover { background: color-mix(in srgb, var(--primary-color) 10%, transparent); }
  .dlink { padding: 8px 10px; border-radius: 8px; margin: 0 -10px 2px; cursor: pointer; }
  .dpeer { font-size: 13px; font-weight: 500; margin-bottom: 4px; }

  .meter { display: grid; grid-template-columns: minmax(90px, 150px) minmax(60px, 1fr) 34px minmax(0, 100px);
    gap: 8px; align-items: center; font-size: 12px; min-height: 20px; }
  .detail .meter { grid-template-columns: 1fr auto auto; gap: 2px 8px; margin-bottom: 8px; }
  .detail .mlabel { grid-row: 1; grid-column: 1; }
  .detail .mextra { grid-row: 1; grid-column: 2; }
  .detail .mval { grid-row: 1; grid-column: 3; }
  .detail .bar { grid-row: 2; grid-column: 1 / 4; }
  .mlabel { color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .bar { height: 6px; border-radius: 3px; background: var(--soft); overflow: hidden; }
  .bar i { display: block; height: 100%; border-radius: 3px; }
  .bar i.good { background: var(--good); } .bar i.fair { background: var(--fair); }
  .bar i.weak { background: var(--weak); } .bar i.bad { background: var(--bad); }
  .mval { font-weight: 700; text-align: right; font-variant-numeric: tabular-nums; }
  .mextra { color: var(--muted); font-size: 11.5px; white-space: nowrap; }

  .list { padding: 4px 20px 16px; }
  .lhead { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .chips { display: flex; gap: 6px; }
  .chip { border: 1px solid var(--line); background: none; color: var(--primary-text-color); border-radius: 16px;
    padding: 4px 12px; font: inherit; font-size: 12.5px; cursor: pointer; }
  .chip.on { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color, #fff); }
  .row { display: grid; grid-template-columns: minmax(220px, 0.9fr) 1fr 1fr; gap: 6px 24px; align-items: center;
    padding: 10px 8px; border-top: 1px solid var(--line); cursor: pointer; border-radius: 6px; transition: opacity .15s; }
  .row:hover, .row.hover { background: var(--soft); }
  .row .meter { grid-template-columns: 132px minmax(40px, 1fr) 30px 92px; }
  .pair { display: flex; align-items: center; gap: 6px; font-size: 13.5px; font-weight: 500; min-width: 0; flex-wrap: wrap; }
  .dotlv { width: 8px; height: 8px; border-radius: 50%; flex: none; }
  .dotlv.good { background: var(--good); } .dotlv.fair { background: var(--fair); }
  .dotlv.weak { background: var(--weak); } .dotlv.bad { background: var(--bad); } .dotlv.none { background: var(--none); }
  @container (max-width: 760px) {
    .main { grid-template-columns: 1fr; }
    .detail { border-left: 0; border-top: 1px solid var(--line); max-height: none; }
    .map { min-height: 0; }
    .head { padding: 16px; }
    .stats { width: 100%; display: grid; grid-template-columns: repeat(auto-fit, minmax(84px, 1fr)); }
    .list { padding: 4px 12px 12px; }
    .row { grid-template-columns: 1fr; }
    .row .meter { grid-template-columns: 1fr auto auto; gap: 2px 8px; }
    .row .mlabel { grid-row: 1; grid-column: 1; } .row .mextra { grid-row: 1; grid-column: 2; }
    .row .mval { grid-row: 1; grid-column: 3; } .row .bar { grid-row: 2; grid-column: 1 / 4; }
  }
</style>`;

if (!customElements.get("thread-mesh-card")) {
  customElements.define("thread-mesh-card", ThreadMeshCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "thread-mesh-card",
    name: "Thread Mesh",
    description: "Thread mesh map with per-link signal in both directions.",
  });
}
