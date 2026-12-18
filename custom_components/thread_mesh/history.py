"""Complete-scan snapshots and observations, independent of Home Assistant."""

from collections import Counter

DAY = 86400
MAX_CHANGES = 500


def topology_changes(previous: dict, current: dict) -> list[dict]:
    """Compare snapshots by extended address, not router ID or display name."""
    changes = []
    for ext, node in current.items():
        old = previous.get(ext)
        if old is None:
            changes.append({"kind": "seen", "id": ext, "name": node["name"]})
        elif old["parent"] and node["parent"] and old["parent"] != node["parent"]:
            changes.append(
                {
                    "kind": "parent",
                    "id": ext,
                    "name": node["name"],
                    "before": previous[old["parent"]]["name"],
                    "after": current[node["parent"]]["name"],
                }
            )
    for ext, node in previous.items():
        if ext not in current:
            changes.append({"kind": "missing", "id": ext, "name": node["name"]})
    return changes


def _readings(snapshot: dict) -> dict:
    """Key by receiver and sender: link order and available directions may change."""
    readings = {}
    for link in snapshot["links"]:
        for rx, tx in (("a", "b"), ("b", "a")):
            if (value := link[f"{rx}_rssi"]) is not None:
                readings[link[rx], link[tx]] = value
    return readings


def _findings(nodes: dict, changes: list, oldest: dict, latest: dict) -> list[dict]:
    findings = []
    counts = Counter((c["id"], c["kind"]) for c in changes)
    for ext, node in nodes.items():
        for change, threshold, kind in (
            ("parent", 3, "parent_switches"),
            ("missing", 2, "intermittent"),
        ):
            if (count := counts[ext, change]) >= threshold:
                findings.append({"kind": kind, "id": ext, "name": node["name"], "count": count})
    baseline = _readings(oldest)
    for (rx, tx), value in _readings(latest).items():
        before = baseline.get((rx, tx))
        if before is not None and value < -80 and before - value >= 10:
            findings.append(
                {
                    "kind": "signal_drop",
                    "id": rx,
                    "name": nodes[rx]["name"],
                    "peer": tx,
                    "peer_name": nodes[tx]["name"],
                    "before": before,
                    "after": value,
                    "since": oldest["updated"],
                }
            )
    return findings


def record(history: dict, snapshot: dict) -> tuple[dict, list, list]:
    """Return new history, new changes and newly active findings. Newest first."""
    now = snapshot["updated"]
    samples = [s for s in history.get("samples", []) if now - DAY <= s["updated"] < now]
    if not samples or samples[0]["border_router"] != snapshot["border_router"]:
        return {"samples": [snapshot], "changes": [], "findings": []}, [], []

    previous = {n["id"]: n for n in samples[0]["nodes"]}
    current = {n["id"]: n for n in snapshot["nodes"]}
    new = [{**change, "time": now} for change in topology_changes(previous, current)]
    changes = (new + [c for c in history["changes"] if c["time"] >= now - DAY])[:MAX_CHANGES]
    findings = _findings(current, changes, samples[-1], snapshot)
    active = {(f["kind"], f["id"], f.get("peer")) for f in history["findings"]}
    alerts = [f for f in findings if (f["kind"], f["id"], f.get("peer")) not in active]

    # Keep the two latest scans plus the first scan in each UTC hour.
    hourly = {s["updated"] // 3600: s for s in samples}
    kept = [snapshot, samples[0], *(s for s in hourly.values() if s is not samples[0])]
    return {"samples": kept, "changes": changes, "findings": findings}, new, alerts
