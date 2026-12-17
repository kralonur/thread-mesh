# Thread Mesh for Home Assistant

Signal strength for every link in your Thread network, in both directions, read
straight from the OpenThread Border Router. Works for any Thread device, Matter or
not; Matter is optional and only adds names and the device's own view of its link.

## How it works

The [OTBR REST API](https://github.com/openthread/ot-br-posix/blob/main/src/rest/openapi.yaml)
(`/api/actions`) can send Thread network diagnostic requests to any router:

- the border router and each router report their **router neighbors** and
  **children** with average RSSI and frame error rate;
- route and child tables add link quality (LQ 0–3) in both directions;
- if the Matter integration is loaded, each Matter device's neighbor table adds the
  RSSI seen from the device's side, plus its Home Assistant name and room.

Every poll queues the tasks, waits for answers, and deletes its tasks and results.

## Requirements

- Home Assistant 2026.11 or later.
- An OpenThread Border Router whose REST API includes `/api/actions` (OTBR builds from
  2025 on). Check with `curl http://<otbr>:8081/api/actions`; it should return `[]`.
  The API must be reachable from Home Assistant.

## Install

Add this repository to HACS as a custom integration repository, install
**Thread Mesh**, restart, then add the integration. The border router URL is
prefilled from the OTBR integration when there is one.

## Entities

- **Thread devices**: node count. Its attributes hold the whole graph for the card.
- **Thread signal**, one per device: the weaker direction of a child's link to its
  parent, or a router's weakest router link. Matter devices get it on their existing
  device; others get a device of their own.
- **Signal from …** (optional, *Signal sensor for every link direction* in the
  options): one RSSI sensor per direction of every link, on the receiving device, with
  link quality and frame error rate as attributes. Gives each link its own history.

## Card

The card is loaded automatically.

```yaml
type: custom:thread-mesh-card
```

Each router lists its router links (⇄) and children (↳). **Here** is how the router
hears the peer, **There** how the peer hears the router.

## Credits

Inspired by [ha-thread-rssi](https://github.com/thomaswitt/ha-thread-rssi), which reads
neighbor tables over Matter.
