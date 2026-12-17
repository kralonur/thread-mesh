// Thread Mesh card: routers with their router links and children, both link directions.
const ROLE = {
  leader: "Leader", router: "Router", reed: "REED", end_device: "End device",
  sleepy: "Sleepy", detached: "Detached", unknown: "Unknown",
};

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

function level(rssi) {
  if (rssi == null) return "none";
  if (rssi >= -70) return "good";
  if (rssi >= -80) return "fair";
  if (rssi >= -88) return "weak";
  return "bad";
}

function cell(rssi, lq, err) {
  if (rssi == null && lq == null) return `<td class="none">–</td>`;
  const bits = [];
  if (lq != null) bits.push(`LQ ${lq}`);
  if (err != null && err > 0) bits.push(`${err}% err`);
  return `<td class="${level(rssi)}"><b>${rssi == null ? "?" : rssi}</b>${
    bits.length ? `<small>${bits.join(" · ")}</small>` : ""}</td>`;
}

class ThreadMeshCard extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    this._rendered = null;
  }

  static getStubConfig() {
    return {};
  }

  getCardSize() {
    return 6;
  }

  _entity() {
    const id = this._config.entity;
    if (id) return this._hass.states[id];
    return Object.values(this._hass.states).find(
      (s) => Array.isArray(s.attributes.nodes) && Array.isArray(s.attributes.links)
        && s.entity_id.startsWith("sensor."),
    );
  }

  set hass(hass) {
    this._hass = hass;
    const state = this._entity();
    const key = state ? `${state.entity_id}:${state.last_updated}` : "none";
    if (key === this._rendered) return;
    this._rendered = key;
    this._render(state);
  }

  _render(state) {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    if (!state) {
      this.shadowRoot.innerHTML = `<ha-card header="Thread mesh"><div class="body">No Thread Mesh sensor found.</div></ha-card>`;
      return;
    }
    const { nodes, links, border_router: br, updated } = state.attributes;
    const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
    const name = (id) => byId[id]?.name ?? `? ${id.slice(-4)}`;
    const isRouter = (n) => n && (n.router_id != null || ["router", "leader"].includes(n.role));

    // Orient every link as (observer row, peer); value seen "at" a side is what that side measured.
    const linksOf = (id) => links
      .filter((l) => l.a === id || l.b === id)
      .map((l) => (l.a === id
        ? { peer: l.b, child: l.child, here: [l.a_rssi, l.a_lq, l.a_err], there: [l.b_rssi, l.b_lq, l.b_err] }
        : { peer: l.a, child: l.child, here: [l.b_rssi, l.b_lq, l.b_err], there: [l.a_rssi, l.a_lq, l.a_err] }));

    const routers = nodes.filter(isRouter).sort((x, y) =>
      (y.id === br) - (x.id === br) || x.name.localeCompare(y.name));
    const placed = new Set(routers.map((r) => r.id));

    let rows = "";
    for (const r of routers) {
      const tags = [r.id === br ? "Border router" : ROLE[r.role] ?? r.role];
      if (r.router_id != null) tags.push(`ID ${r.router_id}`);
      if (r.otbr !== "ok" && r.matter !== "ok") tags.push("no answer");
      rows += `<tr class="head"><th colspan="3">${esc(r.name)} <span class="tag">${esc(tags.join(" · "))}</span></th></tr>`;
      const own = linksOf(r.id).sort((x, y) => x.child - y.child || name(x.peer).localeCompare(name(y.peer)));
      for (const l of own) {
        const peer = byId[l.peer];
        if (l.child && peer?.parent && peer.parent !== r.id) continue;
        if (l.child) placed.add(l.peer);
        const label = l.child ? `↳ ${esc(name(l.peer))}` : `⇄ ${esc(name(l.peer))}`;
        const role = peer ? ROLE[peer.role] ?? peer.role : "";
        rows += `<tr><td class="peer" title="${esc(l.peer)}">${label} <small>${esc(role)}${
          peer?.router_id != null ? ` · ID ${peer.router_id}` : ""}</small></td>${cell(...l.here)}${cell(...l.there)}</tr>`;
      }
    }
    const orphans = nodes.filter((n) => !placed.has(n.id));
    if (orphans.length) {
      rows += `<tr class="head"><th colspan="3">Not linked</th></tr>`;
      for (const n of orphans) {
        rows += `<tr><td class="peer" title="${esc(n.id)}">${esc(n.name)} <small>${esc(ROLE[n.role] ?? n.role)}${
          n.matter && n.matter !== "ok" ? ` · Matter ${esc(n.matter)}` : ""}</small></td><td class="none">–</td><td class="none">–</td></tr>`;
      }
    }

    const age = updated ? Math.round((Date.now() / 1000 - updated) / 60) : null;
    this.shadowRoot.innerHTML = `
      <style>
        .body { padding: 0 16px 16px; }
        table { width: 100%; border-collapse: collapse; font-size: 14px; }
        th, td { padding: 4px 6px; text-align: left; }
        thead th { font-weight: 500; color: var(--secondary-text-color); font-size: 12px; }
        thead th:not(:first-child), td:not(.peer) { text-align: right; white-space: nowrap; width: 1%; }
        tr.head th { padding-top: 14px; border-bottom: 1px solid var(--divider-color); }
        .tag, small { color: var(--secondary-text-color); font-weight: normal; font-size: 12px; }
        td small { display: block; }
        td:not(.peer) small { font-size: 11px; }
        .good b { color: var(--success-color, #43a047); }
        .fair b { color: var(--warning-color, #ffa000); }
        .weak b { color: var(--orange-color, #f57c00); }
        .bad b { color: var(--error-color, #db4437); }
        .none { color: var(--disabled-text-color); }
        .foot { margin-top: 12px; font-size: 12px; color: var(--secondary-text-color); }
      </style>
      <ha-card header="${esc(this._config.title ?? "Thread mesh")}">
        <div class="body">
          <table>
            <thead><tr><th>Link</th><th title="How this router hears the peer">Here dBm</th><th title="How the peer hears this router">There dBm</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
          <div class="foot">${nodes.length} devices · ${links.length} links${age != null ? ` · updated ${age} min ago` : ""}</div>
        </div>
      </ha-card>`;
  }
}

if (!customElements.get("thread-mesh-card")) {
  customElements.define("thread-mesh-card", ThreadMeshCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "thread-mesh-card",
    name: "Thread Mesh",
    description: "Thread routers, children and per-link signal in both directions.",
  });
}
