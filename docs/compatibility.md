# Hardware compatibility

A working Thread radio doesn't guarantee a diagnostic API. **Matter** reads devices paired with Home Assistant, not the hub. **OTBR** reads the border router's network diagnostic tasks. Results apply to the tested setup, not every model or firmware from a vendor.

## Physical tests

| Hardware | Source | Observed result |
| --- | --- | --- |
| DIY OrangePi-C6 running OTBR | OTBR + Matter | 4/4 routers returned diagnostics and extended tables. The map showed six devices and eight links. Rewind retrieved a saved scan after a Home Assistant restart. |
| IKEA KAJPLATS E27 WS globe 1055lm (two bulbs) | Matter in combined mode | Both routers returned neighbor tables. |
| IKEA GRILLPLATS plug | Matter in combined mode | Router returned a neighbor table. |
| IKEA BILRESA dual button | Matter in combined mode | Sleepy end device returned a neighbor table. Sleeping devices may not answer every poll. |

These observations are from **one network**, Home Assistant Core 2026.12.2 and Thread Mesh 0.8.0. After upgrading to 0.9.0 on the same installation, Rewind retrieved the previous map. When one bulb stopped responding, the card reported partial coverage. Once OTBR listed only three routers, coverage showed 3/3 routers and 3/4 Matter tables, with one device offline. A complete OTBR scan doesn't mean all Matter devices are online.

These tests do not establish standalone hub compatibility.

## Hardware reports wanted

| Setup | What to try | Verification |
| --- | --- | --- |
| Thread-capable Apple HomePod or Apple TV, Google Nest or Amazon Echo | Share a Matter-over-Thread device with Home Assistant, then select the discovered Matter network. No OTBR URL is needed. | Physical tests needed for each hub and device combination. |
| SONOFF or Home Assistant Connect radio running Thread RCP firmware with OTBR | Select OTBR if its REST API supports network diagnostics. Otherwise try Matter with paired devices. Zigbee firmware alone won't work. | Physical tests needed. Include the radio, firmware and OTBR build. |
| Another standalone OTBR or the Home Assistant OTBR app | Check whether setup detects the router, accepts its API and receives extended tables. | Build-specific. A successful `/node` request alone isn't enough. |

## Repeatable tests without hardware

- `tests/ha_smoke.py` runs inside Home Assistant Core 2026.12.2. It uses an HTTP OTBR simulator and simulated Matter clients. Tests cover independent same-named networks, OTBR fallback, partial scans, persistence and snapshot permissions.
- The 64-device Matter test uses eight routers, 56 children and 84 links. It checks 64 device sensors, 168 directional sensors, bounded concurrent reads, a missed reply and recovery.
- The [browser demo](demo.html) with `#large` uses a different, sparser 64-device graph. Try searching **Studio sensor 7** in **Devices**, selecting it, then comparing **Routes**. It does not poll any hardware.

## Share a result

1. Note your hub or radio model, firmware if known, and which sources appeared in setup. Don't include network names or IDs.
2. After a scan, open **Compatibility report** at the bottom of the live overview and review the text. **Copy report** copies just this text. If clipboard access is unavailable, select it manually. If setup failed, describe where it stopped instead.
3. Submit a [hardware compatibility report](https://github.com/kralonur/thread-mesh/issues/new?template=compatibility.yml) or [report a bug](https://github.com/kralonur/thread-mesh/issues/new?template=bug.yml). Keep tokens, URLs, extended addresses, pairing codes, operational datasets and unredacted screenshots private.
