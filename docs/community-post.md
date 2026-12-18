# Thread Mesh — map and rewind your Thread network in Home Assistant, with or without OTBR

I wanted to answer a simple question: when a door sensor drops out, can its parent router hear it as well as the sensor hears the router?

I built **Thread Mesh**, a local Home Assistant integration and dashboard card. It can now build a map from Matter-over-Thread devices paired with Home Assistant, without needing an API on your hub. It reads the neighbors that devices report, so the map may be incomplete. If you have an OpenThread Border Router (OTBR) with diagnostic support, you can get router and child tables directly, with or without Matter.

![Thread Mesh with fictional devices](https://raw.githubusercontent.com/kralonur/thread-mesh/main/docs/overview.png)

In this example the patio door hears the kitchen plug at −64 dBm, but the plug hears the door at only −86 dBm. The card flags that 22 dB difference. Network Doctor also shows that the plug used to hear the door at −68 dBm. Select **Rewind** to see which parent the door was using an hour earlier.

With an identified border router you can compare estimated routes in both directions and preview which devices might be affected by unplugging a router. Both modes support individual signal sensors for Home Assistant history. Home Assistant events let you automate alerts for signal drops, repeated parent changes or devices disappearing and returning. Only complete scans count toward those observations. The card shows how many devices or routers replied. Missing readings stay unknown, and the route display is not a packet trace.

**Requirements:** Home Assistant 2026.11+ and either paired Matter-over-Thread devices reporting Thread diagnostics or a reachable OTBR with the `/api/actions` diagnostic API. No extra container or dashboard resource is needed.

**[Installation, screenshots and demo](https://github.com/kralonur/thread-mesh)** · [Route walkthrough](https://raw.githubusercontent.com/kralonur/thread-mesh/main/docs/routes.gif)

On one physical OTBR network I got responses from all four routers and neighbor tables from all four paired IKEA devices. I've also tested a simulated 64-device network. For larger networks the card starts with compact icons. Select one to see just its neighbors, or use search to jump to a device.

I'm looking for beta testers using commercial hubs and different OTBR builds. Please check the [hardware matrix](https://github.com/kralonur/thread-mesh/blob/main/docs/compatibility.md) and [share a result](https://github.com/kralonur/thread-mesh/issues/new?template=compatibility.yml), including partial scans or failed setup. In the live overview, **Compatibility report → Copy report** gives you versions and counts without device names or addresses. Please don't share credentials or unredacted screenshots.
