"""Automated tests for Offline City Maintenance AI Autopilot & Smart AI Watchdog."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from city_autopilot.city_map import find_shortest_path
from city_autopilot.simulation import CitySimulation
from server import ControlRoomApp, make_handler


class TestCityAutopilot(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_blackbox.db"
        self.sim = CitySimulation(db_path=self.db_path, seed=42)
        self.sim.reset(seed_initial_demo=False)
        self.sim.auto_ambient_faults = False

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_detects_broken_power_line_and_leaking_pipe_autonomously(self) -> None:
        self.sim.inject_fault(domain="POWER", asset_id="PWR_05")
        self.sim.inject_fault(domain="WATER", asset_id="WTR_12")
        self.sim.step()

        asset_ids = {inc.asset_id for inc in self.sim.incidents.values()}
        self.assertIn("PWR_05", asset_ids)
        self.assertIn("WTR_12", asset_ids)
        self.assertEqual(self.sim.incidents[next(k for k, v in self.sim.incidents.items() if v.asset_id == "PWR_05")].fault_type, "BROKEN_POWER_LINE")
        self.assertEqual(self.sim.incidents[next(k for k, v in self.sim.incidents.items() if v.asset_id == "WTR_12")].fault_type, "LEAKING_WATER_PIPE")

    def test_severity_ranking_puts_hospital_power_break_above_minor_pipe(self) -> None:
        self.sim.inject_fault(domain="WATER", asset_id="WTR_14")  # Southeast Culvert Pipe (low impact)
        self.sim.inject_fault(domain="POWER", asset_id="PWR_05")  # Hospital Primary Trunk (critical)
        self.sim.step()

        snap = self.sim.get_snapshot()
        ranked = snap["incidents"]
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0]["asset_id"], "PWR_05")
        self.assertGreater(ranked[0]["severity_score"], ranked[1]["severity_score"])
        self.assertEqual(ranked[0]["severity_tier"], "CRITICAL")

    def test_nearest_compatible_truck_dispatched_and_repairs(self) -> None:
        self.sim.inject_fault(domain="POWER", asset_id="PWR_05")
        self.sim.step()

        inc = next(iter(self.sim.incidents.values()))
        self.assertIn(inc.status, ("DISPATCHED", "IN_PROGRESS"))
        self.assertIsNotNone(inc.assigned_truck_id)
        assigned_truck = self.sim.trucks[inc.assigned_truck_id]
        self.assertIn(assigned_truck.specialty, ("POWER", "HYBRID"))

        # Verify truck chose minimum effective A* road cost among compatible trucks
        target_node = inc.nearest_node_id
        best_id = None
        best_cost = float("inf")
        for tid, trk in self.sim.trucks.items():
            if trk.specialty not in ("POWER", "HYBRID"):
                continue
            _, dist = find_shortest_path(self.sim.nodes, trk.home_node_id, target_node)
            cost = dist * (1.12 if trk.specialty == "HYBRID" else 1.0)
            if cost < best_cost:
                best_cost = cost
                best_id = tid
        self.assertEqual(assigned_truck.id, best_id)

        # Run ticks until repaired
        for _ in range(40):
            self.sim.step()
            if self.sim.total_resolved_count >= 1:
                break

        self.assertGreaterEqual(self.sim.total_resolved_count, 1)
        self.assertEqual(self.sim.assets["PWR_05"].status, "NOMINAL")

    def test_watchdog_blocks_sensor_glitch_without_dispatching_truck(self) -> None:
        glitched_sns_id = self.sim.inject_sensor_glitch()
        self.assertIsNotNone(glitched_sns_id)
        self.sim.step()

        self.assertEqual(len(self.sim.incidents), 0)
        self.assertEqual(self.sim.watchdog.false_positives_blocked, 1)
        self.assertEqual(self.sim.sensors[glitched_sns_id].health_state, "QUARANTINED")

    def test_watchdog_failover_on_truck_stall(self) -> None:
        self.sim.inject_fault(domain="POWER", asset_id="PWR_05")
        self.sim.step()

        inc = next(iter(self.sim.incidents.values()))
        first_truck_id = inc.assigned_truck_id
        self.assertIsNotNone(first_truck_id)

        stalled_id = self.sim.inject_truck_stall()
        self.assertEqual(stalled_id, first_truck_id)

        # Next steps: Watchdog catches stall, releases incident, and Autopilot dispatches another unit
        self.sim.step()
        self.sim.step()

        self.assertGreaterEqual(self.sim.watchdog.truck_failovers, 1)
        reassigned_inc = self.sim.incidents[inc.id]
        self.assertIsNotNone(reassigned_inc.assigned_truck_id)
        self.assertNotEqual(reassigned_inc.assigned_truck_id, first_truck_id)

    def test_watchdog_recovers_frozen_autopilot(self) -> None:
        self.sim.inject_autopilot_freeze()
        self.assertTrue(self.sim.autopilot_frozen)

        self.sim.step()
        self.assertFalse(self.sim.autopilot_frozen)
        self.assertGreaterEqual(self.sim.watchdog.autopilot_recoveries, 1)

    def test_offline_sqlite_persistence(self) -> None:
        self.sim.inject_fault(domain="WATER", asset_id="WTR_04")
        self.sim.step()
        history = self.sim.blackbox.get_recent_history(limit=20)
        self.assertGreaterEqual(history["total_incidents"], 1)
        self.assertGreaterEqual(history["total_events"], 1)

    def test_control_room_app_and_static_assets_exist(self) -> None:
        app = ControlRoomApp(sim=self.sim)
        handler_cls = make_handler(app)
        self.assertTrue(callable(handler_cls))
        static_dir = Path(__file__).resolve().parent.parent / "static"
        for fname in ("index.html", "styles.css", "app.js", "sw.js"):
            self.assertTrue((static_dir / fname).is_file(), f"Missing {fname}")
        html = (static_dir / "index.html").read_text(encoding="utf-8")
        self.assertIn("DELHI GRID OPS", html)
        # Verify zero external CDN references for strict offline capability
        self.assertNotIn("https://", html)
        self.assertNotIn("http://", html)


if __name__ == "__main__":
    unittest.main()
