# Thread Mesh for Home Assistant

<p align="center">
  <strong>See who hears whom on your Thread network.</strong><br>
  Map device connections, compare signal in both directions and rewind to see what changed.
</p>

<p align="center">
  <a href="#try-the-demo">Try the demo</a> ·
  <a href="#install"><strong>Install</strong></a> ·
  <a href="#which-setup-do-i-need">Check compatibility</a> ·
  <a href="#automations">Automate alerts</a> ·
  <a href="#troubleshooting">Troubleshooting</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/overview-dark.png">
  <img src="docs/overview.png" alt="Thread Mesh dashboard showing the patio door connected to the kitchen plug, with the weakest link highlighted in amber">
</picture>

<p align="center">
  <a href="docs/overview.png">Light mode</a> ·
  <a href="docs/overview-dark.png">Dark mode</a> ·
  <a href="docs/mobile.png">Mobile</a>
</p>

**Why is the patio door sensor unreliable?** In the example above, the door hears the kitchen plug at **−64 dBm**, but the plug hears the door at just **−86 dBm**. That’s a 22 dB gap on the same link. Network Doctor shows that the signal at the plug dropped **18 dB** since the earlier scan. Use Rewind to check whether the door changed parents.

| Question | Where to look |
| :--- | :--- |
| Which router is my sensor using? | **Map** · Follow the dashed line to its parent. Select the link to compare both receivers. |
| What changed since this morning? | **Rewind** · Compare saved and live maps for new links, missing devices and parent changes. |
| Does this keep happening? | **Network Doctor** · Check the readings behind signal drops, repeated parent switches and disappearances. |
| Can I unplug this router? | **Outage preview** · See which devices would lose their known path without taking anything offline. |
| Can Home Assistant notify me? | **Automations** · Trigger on a new finding or track individual signal readings in Home Assistant history. |

## Try the demo

**No hardware or Home Assistant required.** [Download the repository](https://github.com/kralonur/thread-mesh/archive/refs/heads/main.zip), unzip it and open `docs/demo.html` in your browser. The [demo](docs/demo.html) runs the actual dashboard card with fictional devices.

1. Select **Rewind** to find the patio door’s previous parent.
2. Choose **Back to live → Kitchen plug ↔ Patio door** to inspect that 22 dB gap.
3. Open **Routes → Desk lamp** to compare two possible paths to the border router.

![Route walkthrough: inspecting a weak link and comparing the desk lamp’s estimated routes](docs/routes.gif)

For a different network, append `#matter` (no OTBR) or `#large` (64 devices) to the file URL and reload.

<details>
<summary><strong>See the mobile dashboard in dark mode</strong></summary>

<p align="center"><img src="docs/mobile.png" width="320" alt="Dark mode on a phone, showing eight Thread devices and the weak patio door link"></p>

</details>

## Which setup do I need?

**Home Assistant 2026.11+** and at least one source below. You don’t need your own OpenThread Border Router (OTBR) if your Matter-over-Thread devices report neighbor tables to Home Assistant.

| Your setup | Choose | What you can see |
| --- | --- | --- |
| Matter-over-Thread devices paired with Home Assistant, even if a HomePod, Apple TV or another commercial hub provides Thread connectivity | Matter | Devices and neighbors in their reported tables. No OTBR URL, new radio or hub credentials required. |
| Home Assistant or standalone OTBR with the [diagnostic REST API](https://github.com/openthread/ot-br-posix/blob/main/src/rest/openapi.yaml) | OTBR | Router and child tables, including non-Matter devices where reported. Requires `/node` (or `/api/node`) and `/api/actions` with network diagnostic tasks. |
| Both on the same Thread network | OTBR with **Also read Matter neighbor tables** enabled | Router diagnostics plus Matter device names, areas, additional measurements and relay hints. |

**Matter mode reads devices, not the commercial hub.** A hub alone, Wi-Fi Matter devices or devices paired only with another ecosystem aren't enough. [Share Matter-over-Thread devices with Home Assistant](https://www.home-assistant.io/integrations/matter/) first. A radio brand alone doesn't determine compatibility: a SONOFF dongle in Zigbee mode, for example, isn't a Thread border router.

The [built-in Matter Server map](https://www.home-assistant.io/blog/2026/06/23/the-matter-upgrade-youve-been-waiting-for/) also uses commissioned devices. Thread Mesh adds directional signal history, Rewind, alerts and optional OTBR data. A dash means a measurement wasn't reported, not a weak signal. **Routes to the border router and the router outage preview require an identified border router.** A Thread leader isn't necessarily a border router.

> [!NOTE]
> **Beta coverage:** Combined scans have been verified on a physical OTBR network with IKEA devices. The 64-device network and Matter-only setup have been tested with simulated sources, not with commercial hubs. See the [hardware compatibility matrix](docs/compatibility.md) for results and gaps.

## Install

[![Open the repository in the Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=kralonur&repository=thread-mesh&category=integration)
[![Start setup](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=thread_mesh)

1. In **Settings → Marketplace**, choose **Add from link** and enter `https://github.com/kralonur/thread-mesh`. Select **Integration**, not dashboard card. If using HACS, add the same URL as a custom integration repository. For manual installation, copy `custom_components/thread_mesh` into your configuration's `custom_components` folder.
2. Install **Thread Mesh**, restart Home Assistant and open **Settings → Devices & services → Add integration → Thread Mesh**.
3. Choose a detected network or OTBR. For **Matter**, confirm the polling interval. For **OTBR**, confirm the prefilled base URL or use **Manual OTBR URL** (usually `http://<otbr-host>:8081`). If nothing is detected, setup opens the manual form. Don't append `/api` or expose the REST API to the internet.
4. Leave **Create Thread Mesh dashboard** on and finish setup. **Refresh the page once** to load the card, then open **Thread Mesh** in the sidebar.

**Already installed?** Go to **Settings → Devices & services → Thread Mesh**, select the **Configure** gear next to your network, turn on **Create Thread Mesh dashboard** and submit. Upgrading alone doesn't add a dashboard.

Each network gets a full-width dashboard linked to its **Thread devices** sensor. Thread Mesh creates it once. Restarts won't undo your edits or bring back a deleted dashboard. If you uninstall the integration, you can remove the dashboard separately under **Settings → Dashboards**.

<details>
<summary><strong>Prefer to add the card to an existing dashboard?</strong></summary>

Turn off **Create Thread Mesh dashboard** during setup. Refresh the page, then choose **Add card → Thread Mesh Diagnostics** or use this manual card. No separate dashboard resource is needed.

```yaml
type: custom:thread-mesh-diagnostics-card
```

The card finds a network sensor automatically. For multiple networks, add the integration once per network and set `entity` on each card to its **Thread devices** sensor. Set `title` to change the heading. Thread Mesh separates networks by extended PAN ID, not name or router ID. Existing OTBR entries keep their sensor IDs.

</details>

<details>
<summary><strong>Upgrading from 0.5 or earlier?</strong></summary>

Change `custom:thread-mesh-card` to `custom:thread-mesh-diagnostics-card` in existing dashboards. The old tag belongs to [another card](https://github.com/IvanAlekseev/thread-mesh-card). Your integration and sensor IDs are unchanged.

</details>

## Troubleshoot a device

- **Start with Needs attention.** It flags missing diagnostics, devices offline in Matter, signals below −80 dBm, link quality below 2, frame errors of 20% or more, and differences of at least 15 dB between receivers. These are troubleshooting clues, not proof that a link is carrying traffic or failing.
- **Select a link.** *At A* means A is the receiver. The map shows the weaker RSSI, lower quality (0–3) or higher error rate among available readings. Dashed lines join children to parents. Use **Issues only** or search by name, area, role or address.
- **Navigate a large map.** Above 12 devices, the overview uses compact icons. Select a device to isolate its connections, a link to see both ends, or a route to follow the hops in order. **Show full map** restores the overview. The searchable table always covers the whole network.
- **Check Recent changes.** The card shows the last 20 observations of new or missing devices and parent changes in 24 hours. Partial and failed scans don't generate changes or alerts. A missing observation doesn't prove a device left the network.
- **Select a router → What if this router goes offline?** The card removes it from a copy of the connectivity calculation and shows children needing a parent and routers losing their known path. Only router links with positive quality in both directions count. This doesn't change the network or predict how it will reconnect.

### Rewind and Network Doctor

Select **Rewind** when an earlier complete scan is available. In Matter-only mode, complete means all known matching Matter devices returned neighbor tables, **not** that the map covers every network device. With OTBR, router diagnostics determine completeness; optional Matter coverage is shown separately. Pick a time to explore that map, including its route tables. **Saved scan → live** lists changes in devices, links, parents and signal shifts of at least 10 dB at the same receiver from the same sender. Comparisons pause while the live scan is incomplete.

**Network Doctor** shows the evidence and a suggested check for each finding. Select a finding to inspect the device or link.

| Finding | Trigger |
| --- | --- |
| `signal_drop` | A direction measured in both the oldest retained scan and the latest scan has dropped at least 10 dB and is now below −80 dBm. |
| `parent_switches` | At least three observed parent changes in 24 hours. Both parents must be known. |
| `intermittent` | A device is visible again after at least two separate disappearances in 24 hours. |

History survives restarts. Each complete scan saves the latest two maps, the first complete map per UTC hour within the past 24 hours and up to 500 changes from that window. This local Home Assistant storage includes device names and addresses. Switching Matter reads on or off resets history to avoid comparing different sources. Removing the integration deletes its history.

### Automations

Use the Home Assistant event trigger `thread_mesh_change` for each `seen`, `missing` or `parent` observation, or `thread_mesh_alert` when a finding first appears. An active finding doesn't fire again on every scan. Both events include `entry_id`, `kind`, `id` (extended address), `name` and `time` (Unix seconds). Filter by `entry_id` for a specific network. Example automation:

```yaml
alias: Notify me about Thread signal drops
triggers:
  - trigger: event
    event_type: thread_mesh_alert
    event_data:
      kind: signal_drop
actions:
  - action: persistent_notification.create
    data:
      title: Thread signal drop
      message: >-
        {{ trigger.event.data.name }} hears {{ trigger.event.data.peer_name }}
        at {{ trigger.event.data.after }} dBm, down from {{ trigger.event.data.before }} dBm.
```

### Compare routes

Select **Routes**, a device, then **To border router** or **From border router**. Arrows show direction. The cost covers only the router-to-router portion; children use their parent. Select another path to compare it without changing the network.

- **Reported next hop** comes from the router's [Enhanced Route table](https://github.com/openthread/openthread/blob/main/include/openthread/netdiag.h). When a direct link exists, the reported relay is an **alternate**. Its onward cost excludes the first hop. **Matter relay** is a separate hint.
- **Estimated path** uses two-way link quality (3 → cost 1, 2 → 2, 1 → 4, 0 → unusable). [OpenThread](https://github.com/openthread/openthread/blob/main/src/core/thread/router_table.cpp) prefers the direct path on a tie. Missing or inconsistent routing data can leave the preferred path unknown. These are not packet traces.

## Sensors and polling

| Sensor | Reading |
| --- | --- |
| Thread devices | Observed node count, with `nodes`, `links`, `scan`, `snapshots` (timestamps) and `findings` attributes for the card. A failed diagnostic scan gives an unknown count, not zero. |
| Thread signal | Per device, the weaker available direction to its parent, or the weakest router link for a router. |
| Signal from … | Optional RSSI sensor on each receiver, with link quality and frame error rate attributes. Enable **Signal sensor for every link direction** for per-link Home Assistant history. |

New installations poll every **10 minutes**. Live Matter reads can affect battery life. Increase the interval or disable **Also read Matter neighbor tables** for OTBR-only scans. Use **Refresh** for a one-off check. A scan has a 100-second diagnostic budget, plus request and cleanup time. When using OTBR, routers with incomplete replies get one individual retry without optional vendor fields. The integration queues diagnostic tasks and attempts to delete its own results and tasks afterward.

## Troubleshooting

- **Dashboard shows a configuration error after setup:** refresh the page to load the new card. If automatic dashboard creation isn't offered, add **Thread Mesh Diagnostics** to an existing dashboard.
- **Matter network missing:** discovery uses the cached Thread interface address and extended PAN ID from Home Assistant's loaded Matter integrations. Devices without these values are excluded rather than assigned by name. Verify that the device is paired with Home Assistant, online and using Thread. Check that the Matter integration has finished loading, then reopen setup.
- **Partial Matter scan:** one or more selected devices didn't return a neighbor table. Sleeping, offline or unsupported devices may limit coverage. Thread Mesh doesn't save partial maps for change detection. When a configured OTBR is unreachable or reports another network, matching Matter readings can still be shown as a partial view.
- **OTBR setup fails:** from the Home Assistant network, check the [OTBR JSON:API](https://github.com/openthread/ot-br-posix/blob/main/src/rest/README.md) with `curl -H 'Accept: application/vnd.api+json' http://<otbr-host>:8081/api/actions`. Expect a JSON object with a `data` array, possibly empty. A working `/api/node` alone does not establish support for diagnostic tasks.
- **OTBR scan failed:** compare `/node` and `/api/node` from the Home Assistant network. Some builds cache a pre-attachment address in `/api/node`. Thread Mesh prefers the live `/node` address and falls back to `/api/node` when needed. If a reverse proxy is in use, allow Home Assistant to reach both paths.
- **Partial OTBR scan:** the border router's route table sets the expected count, including itself. A complete scan requires each expected router to return a route table and at least one extended table (`children` or `routerNeighbors`). This doesn't guarantee every child or measurement is visible. Check the OTBR build and retry before moving devices.
- **No reported next hop:** the integration probes Enhanced Route separately. Reload the integration to retry the probe after a firmware upgrade or transient failure.

## Help test Thread Mesh

Using a commercial hub, a different OTBR build or a larger network? **Partial scans and failed setups are useful too.** Check the [hardware matrix](docs/compatibility.md) to see which setups still need testing.

In the live overview, choose **Compatibility report → Copy report**. It copies software versions and scan counts, not names or addresses. Nothing is sent automatically. Review the text before sharing.

[**Share a hardware result →**](https://github.com/kralonur/thread-mesh/issues/new?template=compatibility.yml) · [Report a bug](https://github.com/kralonur/thread-mesh/issues/new?template=bug.yml)

**Need more detail?** Use **Settings → Devices & services → Thread Mesh → ⋮ → Download diagnostics**. Thread Mesh exports options and aggregate counts. Check the full file for Home Assistant metadata before sharing. Redact screenshots and event data. Never post Thread credentials or a raw operational dataset.
