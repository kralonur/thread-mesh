"""History is bounded, durable as JSON and only compares equivalent readings."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "thread_mesh"))

from history import DAY, record  # noqa: E402


def sample(now, parent="a", rssi=-71, reverse=False, present=True):
    nodes = [{"id": key, "parent": None, "name": key} for key in ("a", "b")]
    if present:
        nodes.append({"id": "c", "parent": parent, "name": "Sensor"})
    link = {"a": "a", "b": "b", "a_rssi": rssi, "b_rssi": -58}
    if reverse:
        link = {"b": "a", "a": "b", "b_rssi": rssi, "a_rssi": -58}
    return {"nodes": nodes, "links": [link], "updated": now, "border_router": "a"}


class HistoryTest(unittest.TestCase):
    def test_drop_matches_the_same_receiver_and_only_alerts_on_entry(self):
        history, _, _ = record({}, sample(1))
        for now, reading in enumerate((None, -80), start=2):
            history, _, alerts = record(history, sample(now, rssi=reading))
            self.assertFalse(alerts)
        history, _, alerts = record(history, sample(4, rssi=-81, reverse=True))
        self.assertEqual(
            alerts,
            [
                {
                    "kind": "signal_drop",
                    "id": "a",
                    "name": "a",
                    "peer": "b",
                    "peer_name": "b",
                    "before": -71,
                    "after": -81,
                    "since": 1,
                }
            ],
        )
        history, _, alerts = record(json.loads(json.dumps(history)), sample(5, rssi=-89))
        self.assertFalse(alerts)
        self.assertEqual(history["findings"][0]["after"], -89)
        history, _, _ = record(history, sample(6))
        self.assertFalse(history["findings"])
        history, _, alerts = record(history, sample(7, rssi=-89))
        self.assertEqual(len(alerts), 1)

    def test_parent_changes_survive_restart_and_age_out(self):
        history = {}
        for now, parent in enumerate("ababa"):
            history, changes, alerts = record(json.loads(json.dumps(history)), sample(now, parent))
            self.assertEqual(bool(changes), now > 0)
            self.assertEqual(bool(alerts), now == 3)
        self.assertEqual(history["findings"][0]["count"], 4)
        history, changes, alerts = record(history, sample(DAY + 3))
        self.assertFalse(history["findings"])
        self.assertEqual(len(history["changes"]), 2)
        self.assertFalse(changes or alerts)

    def test_missing_is_an_observation_not_an_offline_state(self):
        history = {}
        for now, present in enumerate([True, False, False, True, False, True, True]):
            history, _, alerts = record(history, sample(now, present=present))
            if now == 5:
                self.assertEqual(alerts[0]["kind"], "intermittent")
                self.assertEqual(alerts[0]["count"], 2)
            else:
                self.assertFalse(alerts)

    def test_hourly_sampling_and_expired_baseline(self):
        history = {}
        for now in range(0, 2 * DAY, 60):
            history, _, _ = record(history, sample(now))
        times = [s["updated"] for s in history["samples"]]
        self.assertEqual(times[:2], [now, now - 60])
        self.assertEqual(times[2:], list(reversed(range(DAY, 2 * DAY, 3600))))
        history, changes, alerts = record(history, sample(4 * DAY, parent="b", rssi=-90))
        self.assertEqual(len(history["samples"]), 1)
        self.assertFalse(changes or alerts)
