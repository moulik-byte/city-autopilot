"""Real-time offline city maintenance simulation, fault physics, and state serialization."""

from __future__ import annotations

import math
import random
import threading
import time
from collections import deque
from typing import Deque, Dict, List, Optional

from .ai_engine import OfflineAIEngine
from .city_map import (
    MAP_HEIGHT,
    MAP_WIDTH,
    build_city_topology,
    find_shortest_path,
    get_delhi_geo_features,
    nearest_node_to_point,
)
from .models import Facility, GridAsset, Incident, LogEntry, RepairTruck, RoadNode, SensorNode
from .storage import OfflineBlackBox
from .watchdog import SmartAIWatchdog


class CitySimulation:
    """Thread-safe simulation state + AI Autopilot + Smart AI Watchdog."""

    def __init__(self, db_path=None, seed: Optional[int] = None) -> None:
        self._lock = threading.RLock()
        self._rng = random.Random(seed)
        self.blackbox = OfflineBlackBox(db_path=db_path)
        self.ai = OfflineAIEngine()
        self.watchdog = SmartAIWatchdog()

        self.nodes: Dict[str, RoadNode] = {}
        self.facilities: Dict[str, Facility] = {}
        self.assets: Dict[str, GridAsset] = {}
        self.sensors: Dict[str, SensorNode] = {}
        self.trucks: Dict[str, RepairTruck] = {}
        self.geo_features: Dict[str, object] = get_delhi_geo_features()

        self.incidents: Dict[str, Incident] = {}
        self.resolved_incidents: Deque[Incident] = deque(maxlen=25)
        self.logs: Deque[LogEntry] = deque(maxlen=80)
        self.telemetry_history: Deque[Dict[str, float]] = deque(maxlen=40)

        self.tick_count: int = 0
        self.autopilot_enabled: bool = True
        self.autopilot_frozen: bool = False
        self.auto_ambient_faults: bool = True
        self.speed_multiplier: float = 1.0
        self.paused: bool = False

        self._incident_seq: int = 0
        self._log_seq: int = 0
        self.total_resolved_count: int = 0
        self.avg_response_ticks: float = 0.0
        self._response_samples: List[int] = []

        self.reset(seed_initial_demo=True)

    def reset(self, seed_initial_demo: bool = True) -> None:
        with self._lock:
            self.nodes, self.facilities, self.assets, self.sensors, self.trucks = build_city_topology()
            self.incidents.clear()
            self.resolved_incidents.clear()
            self.logs.clear()
            self.telemetry_history.clear()
            self.watchdog = SmartAIWatchdog()
            self.tick_count = 0
            self.autopilot_frozen = False
            self._incident_seq = 0
            self.total_resolved_count = 0
            self._response_samples.clear()
            self.avg_response_ticks = 0.0

            self._log(
                "SYSTEM",
                "INFO",
                "Offline City Maintenance AI Autopilot & Smart AI Watchdog initialized (100% local mode).",
            )

            # Warm up telemetry history
            for _ in range(15):
                self.telemetry_history.append(
                    {
                        "power_stability": round(98.5 + self._rng.uniform(-1.0, 1.0), 1),
                        "water_pressure": round(97.8 + self._rng.uniform(-1.2, 1.0), 1),
                        "active_incidents": 0,
                    }
                )

            if seed_initial_demo:
                # Seed a minor Trans-Yamuna pipe leak and a critical AIIMS power feeder break
                self.inject_fault(domain="WATER", asset_id="WTR_12")
                self.inject_fault(domain="POWER", asset_id="PWR_05")

    def _log(self, source: str, level: str, message: str, meta: Optional[dict] = None) -> None:
        self._log_seq += 1
        now = time.time()
        entry = LogEntry(
            id=f"LOG_{self._log_seq:05d}",
            timestamp=now,
            tick=self.tick_count,
            source=source,
            level=level,
            message=message,
            meta=meta or {},
        )
        self.logs.appendleft(entry)
        self.blackbox.record_event(now, self.tick_count, source, level, message, meta)

    def _unfreeze_autopilot(self) -> None:
        self.autopilot_frozen = False

    def inject_fault(self, domain: Optional[str] = None, asset_id: Optional[str] = None) -> Optional[str]:
        """Inject a realistic broken power line or leaking water pipe on the grid."""
        with self._lock:
            candidates = [
                a
                for a in self.assets.values()
                if a.status == "NOMINAL" and (domain is None or a.domain == domain)
            ]
            if asset_id and asset_id in self.assets:
                asset = self.assets[asset_id]
            elif candidates:
                asset = self._rng.choice(candidates)
            else:
                return None

            sensor = self.sensors[f"SNS_{asset.id}"]
            if sensor.health_state != "ONLINE":
                sensor.health_state = "ONLINE"
                sensor.quarantine_ticks = 0

            asset.status = "FAULTED"
            asset.health = 28.0 if asset.domain == "POWER" else 42.0
            sensor.injected_fault = "REAL_BREAK" if asset.domain == "POWER" else "REAL_LEAK"

            # Apply physical signature immediately so next evaluation picks it up cleanly
            self._apply_fault_telemetry(asset, sensor, intensity=1.0)
            self._log(
                "SYSTEM",
                "WARN",
                f"Grid anomaly emerging on {asset.name} ({asset.domain}) — awaiting AI sensor detection.",
                {"asset_id": asset.id, "domain": asset.domain},
            )
            return asset.id

    def _apply_fault_telemetry(self, asset: GridAsset, sensor: SensorNode, intensity: float = 1.0) -> None:
        if asset.domain == "POWER":
            sensor.primary_val = round(sensor.primary_baseline * max(0.05, 0.22 - 0.1 * intensity), 2)
            sensor.secondary_val = round(sensor.secondary_baseline * 0.18, 1)
            sensor.noise_val = round(sensor.noise_baseline * (4.2 + self._rng.uniform(0.0, 1.4)), 1)
        else:
            sensor.primary_val = round(sensor.primary_baseline * max(0.25, 0.44 - 0.1 * intensity), 2)
            sensor.secondary_val = round(sensor.secondary_baseline * (1.58 + self._rng.uniform(0.0, 0.25)), 1)
            sensor.noise_val = round(sensor.noise_baseline * (3.5 + self._rng.uniform(0.0, 1.2)), 1)

        # Sympathetic physical ripple on neighbor assets on the same grid
        for nb_aid in asset.neighbor_assets:
            nb_asset = self.assets.get(nb_aid)
            nb_sns = self.sensors.get(f"SNS_{nb_aid}")
            if nb_asset and nb_sns and nb_asset.status == "NOMINAL" and nb_sns.health_state == "ONLINE":
                if asset.domain == "POWER":
                    nb_sns.secondary_val = round(nb_sns.secondary_baseline * 1.14, 1)
                    nb_sns.primary_val = round(nb_sns.primary_baseline * 0.94, 2)
                else:
                    nb_sns.primary_val = round(nb_sns.primary_baseline * 0.91, 2)
                    nb_sns.secondary_val = round(nb_sns.secondary_baseline * 1.11, 1)

    def inject_sensor_glitch(self) -> Optional[str]:
        """Watchdog Chaos Test: inject an uncorroborated single-channel sensor glitch."""
        with self._lock:
            candidates = [
                s
                for s in self.sensors.values()
                if s.health_state == "ONLINE" and self.assets[s.asset_id].status == "NOMINAL"
            ]
            if not candidates:
                return None
            sns = self._rng.choice(candidates)
            sns.injected_fault = "GLITCH"
            # Corrupt only primary reading, leaving secondary & acoustic/arc flat and neighbors undisturbed
            sns.primary_val = round(sns.primary_baseline * 0.08, 2)
            sns.secondary_val = sns.secondary_baseline
            sns.noise_val = sns.noise_baseline
            self._log(
                "SYSTEM",
                "WARN",
                f"Chaos Test: Injected corrupt sensor telemetry spike on {sns.id}.",
                {"sensor_id": sns.id},
            )
            return sns.id

    def inject_truck_stall(self) -> Optional[str]:
        """Watchdog Chaos Test: force an en-route repair truck to break down."""
        with self._lock:
            en_route = [t for t in self.trucks.values() if t.status == "EN_ROUTE"]
            if not en_route:
                return None
            trk = self._rng.choice(en_route)
            trk.status = "STALLED"
            trk.stalled_counter = 12
            self._log(
                "SYSTEM",
                "WARN",
                f"Chaos Test: Simulated mechanical breakdown on {trk.callsign} while en route.",
                {"truck_id": trk.id},
            )
            return trk.id

    def inject_autopilot_freeze(self) -> None:
        """Watchdog Chaos Test: freeze the AI Autopilot loop to verify Watchdog auto-recovery."""
        with self._lock:
            self.autopilot_frozen = True
            self._log(
                "SYSTEM",
                "CRITICAL",
                "Chaos Test: Simulated AI Autopilot inference loop freeze!",
            )

    def trigger_storm(self) -> List[str]:
        """Trigger a multi-utility city storm surge (3 simultaneous faults)."""
        with self._lock:
            created: List[str] = []
            for dom in ("POWER", "WATER", "POWER"):
                aid = self.inject_fault(domain=dom)
                if aid:
                    created.append(aid)
            self._log(
                "SYSTEM",
                "CRITICAL",
                f"Storm Surge triggered! {len(created)} grid faults injected across city.",
            )
            return created

    def manual_dispatch(self, incident_id: str, truck_id: Optional[str] = None) -> bool:
        """Allow control room operator to manually dispatch a truck to an incident."""
        with self._lock:
            inc = self.incidents.get(incident_id)
            if not inc or inc.status == "RESOLVED":
                return False

            if truck_id and truck_id in self.trucks:
                trk = self.trucks[truck_id]
                if trk.status in ("STALLED", "ON_SITE"):
                    return False
                target_node = inc.nearest_node_id or nearest_node_to_point(self.nodes, inc.x, inc.y)
                path, dist = find_shortest_path(self.nodes, trk.current_node_id, target_node)
                if not path:
                    return False
                self._assign_truck_to_incident(trk, inc, path, dist, source="DISPATCH", reason="Manual operator override")
                return True

            choice = self.ai.select_best_truck(inc, self.trucks, self.nodes, self.incidents)
            if not choice:
                return False
            trk, path, dist, preempted = choice
            if preempted:
                self._release_preempted(preempted, trk)
            self._assign_truck_to_incident(trk, inc, path, dist, source="DISPATCH", reason="Operator-triggered AI nearest dispatch")
            return True

    def _release_preempted(self, preempted: Incident, truck: RepairTruck) -> None:
        preempted.status = "DETECTED"
        preempted.assigned_truck_id = None
        self._log(
            "AUTOPILOT",
            "WARN",
            f"Pre-empted {truck.callsign} from low-priority {preempted.asset_name} ({preempted.severity_score}/100) for higher emergency.",
            {"preempted_incident": preempted.id, "truck_id": truck.id},
        )

    def _assign_truck_to_incident(
        self,
        truck: RepairTruck,
        incident: Incident,
        path: List[str],
        dist: float,
        source: str = "AUTOPILOT",
        reason: str = "Nearest compatible unit via A* street routing",
    ) -> None:
        truck.status = "EN_ROUTE"
        truck.assigned_incident_id = incident.id
        truck.route = path
        truck.route_index = 0
        truck.segment_progress = 0.0
        truck.repair_progress = 0.0
        truck.stall_ticks = 0
        truck.last_progress_pos = (truck.x, truck.y)
        truck.eta_seconds = round(dist / max(truck.speed, 1.0) * 0.35, 1)

        incident.status = "DISPATCHED"
        incident.assigned_truck_id = truck.id
        if incident.dispatched_ts is None:
            incident.dispatched_ts = time.time()

        self.blackbox.upsert_incident(
            incident.id,
            incident.domain,
            incident.fault_type,
            incident.asset_name,
            incident.severity_score,
            incident.severity_tier,
            truck.callsign,
            incident.status,
            incident.detected_ts,
            incident.resolved_ts,
        )

        self._log(
            source,
            "INFO",
            f"Dispatched {truck.callsign} ({truck.specialty}) -> {incident.asset_name} "
            f"[Score {incident.severity_score}/100, {len(path)-1} blocks, ETA {truck.eta_seconds}s] ({reason}).",
            {"truck_id": truck.id, "incident_id": incident.id, "distance": round(dist, 1)},
        )

    def step(self) -> None:
        """Advance simulation, AI inference, Watchdog supervision, and truck kinematics by 1 tick."""
        with self._lock:
            if self.paused:
                return

            self.tick_count += 1

            # 1. Update sensor telemetry physics
            self._update_sensor_telemetry()

            # 2. Ambient random emergency generator (keeps city lively if queue is quiet)
            if self.auto_ambient_faults and self.tick_count % 28 == 0:
                active_cnt = sum(1 for i in self.incidents.values() if i.status != "RESOLVED")
                if active_cnt < 2 and self._rng.random() < 0.72:
                    dom = self._rng.choice(["POWER", "WATER"])
                    self.inject_fault(domain=dom)

            # 3. AI Autopilot cycle (skipped if frozen, so Watchdog catches & heals it!)
            if self.autopilot_enabled and not self.autopilot_frozen:
                t0 = time.perf_counter()
                self._run_autopilot_cycle()
                latency_ms = (time.perf_counter() - t0) * 1000.0
                self.watchdog.record_autopilot_heartbeat(self.tick_count, latency_ms)

            # 4. Smart AI Watchdog supervision
            self.watchdog.supervise(
                tick=self.tick_count,
                autopilot_enabled=self.autopilot_enabled,
                autopilot_frozen=self.autopilot_frozen,
                sensors=self.sensors,
                trucks=self.trucks,
                incidents=self.incidents,
                unfreeze_autopilot_fn=self._unfreeze_autopilot,
                log_fn=self._log,
            )

            # If Watchdog just recovered the Autopilot, run an immediate catch-up dispatch
            if self.autopilot_enabled and not self.autopilot_frozen and self.watchdog.last_autopilot_tick < self.tick_count:
                t0 = time.perf_counter()
                self._run_autopilot_cycle()
                self.watchdog.record_autopilot_heartbeat(self.tick_count, (time.perf_counter() - t0) * 1000.0)

            # 5. Update truck movement and on-site repairs
            self._step_trucks()

            # 6. Record telemetry KPI sample
            self._record_kpis()

    def _update_sensor_telemetry(self) -> None:
        for asset in self.assets.values():
            sns = self.sensors[f"SNS_{asset.id}"]
            if sns.health_state == "QUARANTINED":
                continue

            if sns.injected_fault == "GLITCH":
                # Keep glitch isolated until Watchdog validates and quarantines it
                continue
            elif asset.status == "FAULTED":
                self._apply_fault_telemetry(asset, sns, intensity=1.0)
            else:
                # Gentle nominal sensor jitter around baseline
                sns.primary_val = round(sns.primary_baseline * (1.0 + self._rng.uniform(-0.018, 0.018)), 2)
                sns.secondary_val = round(sns.secondary_baseline * (1.0 + self._rng.uniform(-0.025, 0.025)), 1)
                sns.noise_val = round(sns.noise_baseline * (1.0 + self._rng.uniform(-0.06, 0.06)), 1)

    def _run_autopilot_cycle(self) -> None:
        # Step A: Evaluate all sensors for anomalies
        candidates = self.ai.evaluate_sensors(self.sensors, self.assets)
        existing_by_asset = {
            inc.asset_id: inc
            for inc in self.incidents.values()
            if inc.status != "RESOLVED"
        }

        for sensor, confidence, fault_type in candidates:
            if sensor.asset_id in existing_by_asset:
                continue

            # Watchdog physical & neighbor integrity check BEFORE raising an emergency
            if not self.watchdog.validate_sensor_integrity(sensor, self.assets, self.sensors, self.tick_count, self._log):
                continue

            asset = self.assets[sensor.asset_id]
            self._incident_seq += 1
            inc_id = f"INC-{self._incident_seq:03d}"
            mx, my = asset.midpoint
            n_node = nearest_node_to_point(self.nodes, mx, my)
            score, tier, breakdown, reasons = self.ai.score_incident(asset)

            inc = Incident(
                id=inc_id,
                domain=asset.domain,
                fault_type=fault_type,
                asset_id=asset.id,
                asset_name=asset.name,
                sensor_id=sensor.id,
                nearest_node_id=n_node,
                x=mx,
                y=my,
                severity_score=score,
                severity_tier=tier,
                breakdown=breakdown,
                reasons=reasons,
                affected_population=asset.population_served,
                critical_facilities=list(asset.critical_facilities),
                status="DETECTED",
                detected_tick=self.tick_count,
                detected_ts=time.time(),
                confidence=confidence,
            )
            self.incidents[inc_id] = inc
            existing_by_asset[asset.id] = inc
            self.blackbox.upsert_incident(
                inc.id,
                inc.domain,
                inc.fault_type,
                inc.asset_name,
                inc.severity_score,
                inc.severity_tier,
                None,
                inc.status,
                inc.detected_ts,
            )
            self._log(
                "AUTOPILOT",
                "CRITICAL" if tier == "CRITICAL" else "WARN",
                f"Detected {fault_type.replace('_', ' ')} on {asset.name} "
                f"(conf {int(confidence*100)}%, Z={sensor.z_score}) -> Priority {tier} ({score}/100).",
                {"incident_id": inc.id, "score": score, "tier": tier},
            )

        # Step B: Dynamic re-scoring (escalation over time while unassigned)
        for inc in self.incidents.values():
            if inc.status == "DETECTED":
                inc.escalation_level = min(1.0, (self.tick_count - inc.detected_tick) * 0.025)
                asset = self.assets[inc.asset_id]
                score, tier, breakdown, reasons = self.ai.score_incident(
                    asset,
                    escalation_level=inc.escalation_level,
                    sla_boost=inc.sla_boost,
                )
                inc.severity_score = score
                inc.severity_tier = tier
                inc.breakdown = breakdown
                inc.reasons = reasons

        # Step C: Rank unassigned emergencies worst-first and auto-dispatch nearest repair trucks
        pending = sorted(
            [i for i in self.incidents.values() if i.status == "DETECTED"],
            key=lambda i: i.severity_score,
            reverse=True,
        )

        for inc in pending:
            choice = self.ai.select_best_truck(inc, self.trucks, self.nodes, self.incidents)
            if choice is None:
                continue
            truck, path, dist, preempted = choice
            if preempted:
                self._release_preempted(preempted, truck)
            self._assign_truck_to_incident(truck, inc, path, dist, source="AUTOPILOT")

    def _step_trucks(self) -> None:
        for trk in self.trucks.values():
            if trk.status in ("IDLE", "STALLED"):
                continue

            if trk.status in ("EN_ROUTE", "RETURNING"):
                self._advance_truck_along_route(trk)

            elif trk.status == "ON_SITE":
                inc = self.incidents.get(trk.assigned_incident_id or "")
                if not inc:
                    trk.status = "IDLE"
                    continue
                inc.status = "IN_PROGRESS"
                trk.repair_progress = min(100.0, trk.repair_progress + 12.5 * self.speed_multiplier)
                asset = self.assets[inc.asset_id]
                asset.health = round(min(100.0, 35.0 + trk.repair_progress * 0.65), 1)

                if trk.repair_progress >= 100.0:
                    self._complete_repair(trk, inc)

    def _advance_truck_along_route(self, trk: RepairTruck) -> None:
        if not trk.route or trk.route_index >= len(trk.route) - 1:
            if trk.status == "EN_ROUTE":
                trk.status = "ON_SITE"
                trk.repair_progress = 0.0
                trk.eta_seconds = 0.0
                inc = self.incidents.get(trk.assigned_incident_id or "")
                if inc:
                    inc.status = "IN_PROGRESS"
                    self._log(
                        "DISPATCH",
                        "INFO",
                        f"{trk.callsign} arrived on site at {inc.asset_name}. Autonomous repair started.",
                        {"truck_id": trk.id, "incident_id": inc.id},
                    )
            else:
                trk.status = "IDLE"
                trk.route = []
                trk.route_index = 0
                trk.segment_progress = 0.0
            return

        step_budget = trk.speed * self.speed_multiplier
        while step_budget > 0 and trk.route_index < len(trk.route) - 1:
            a_id = trk.route[trk.route_index]
            b_id = trk.route[trk.route_index + 1]
            na, nb = self.nodes[a_id], self.nodes[b_id]
            seg_len = math.hypot(nb.x - na.x, nb.y - na.y) or 1.0
            remaining_on_seg = (1.0 - trk.segment_progress) * seg_len

            if step_budget >= remaining_on_seg:
                step_budget -= remaining_on_seg
                trk.route_index += 1
                trk.segment_progress = 0.0
                trk.current_node_id = b_id
                trk.x, trk.y = nb.x, nb.y
            else:
                trk.segment_progress += step_budget / seg_len
                trk.x = round(na.x + (nb.x - na.x) * trk.segment_progress, 1)
                trk.y = round(na.y + (nb.y - na.y) * trk.segment_progress, 1)
                step_budget = 0.0

        # Recompute remaining ETA
        rem_dist = 0.0
        if trk.route_index < len(trk.route) - 1:
            cur_a = self.nodes[trk.route[trk.route_index]]
            cur_b = self.nodes[trk.route[trk.route_index + 1]]
            rem_dist += math.hypot(cur_b.x - cur_a.x, cur_b.y - cur_a.y) * (1.0 - trk.segment_progress)
            for idx in range(trk.route_index + 1, len(trk.route) - 1):
                n1, n2 = self.nodes[trk.route[idx]], self.nodes[trk.route[idx + 1]]
                rem_dist += math.hypot(n2.x - n1.x, n2.y - n1.y)
        trk.eta_seconds = round(rem_dist / max(trk.speed, 1.0) * 0.35, 1)

        if trk.route_index >= len(trk.route) - 1:
            if trk.status == "EN_ROUTE":
                trk.status = "ON_SITE"
                trk.repair_progress = 0.0
                trk.eta_seconds = 0.0
                inc = self.incidents.get(trk.assigned_incident_id or "")
                if inc:
                    inc.status = "IN_PROGRESS"
                    self._log(
                        "DISPATCH",
                        "INFO",
                        f"{trk.callsign} arrived on site at {inc.asset_name}. Repair underway.",
                        {"truck_id": trk.id, "incident_id": inc.id},
                    )
            else:
                trk.status = "IDLE"
                trk.route = []
                trk.route_index = 0

    def _complete_repair(self, trk: RepairTruck, inc: Incident) -> None:
        asset = self.assets[inc.asset_id]
        sns = self.sensors[inc.sensor_id]

        asset.status = "NOMINAL"
        asset.health = 100.0
        sns.injected_fault = None
        sns.primary_val = sns.primary_baseline
        sns.secondary_val = sns.secondary_baseline
        sns.noise_val = sns.noise_baseline
        sns.anomaly_score = 0.0
        sns.z_score = 0.0

        inc.status = "RESOLVED"
        inc.resolved_ts = time.time()
        self.resolved_incidents.appendleft(inc)
        self.incidents.pop(inc.id, None)
        self.total_resolved_count += 1

        resp_ticks = max(1, self.tick_count - inc.detected_tick)
        self._response_samples.append(resp_ticks)
        self.avg_response_ticks = round(sum(self._response_samples) / len(self._response_samples), 1)

        self.blackbox.upsert_incident(
            inc.id,
            inc.domain,
            inc.fault_type,
            inc.asset_name,
            inc.severity_score,
            inc.severity_tier,
            trk.callsign,
            "RESOLVED",
            inc.detected_ts,
            inc.resolved_ts,
        )

        trk.repairs_completed += 1
        trk.assigned_incident_id = None
        trk.repair_progress = 0.0

        # Send truck back toward home depot (can still be re-dispatched immediately if needed)
        path, _ = find_shortest_path(self.nodes, trk.current_node_id, trk.home_node_id)
        if len(path) > 1:
            trk.status = "RETURNING"
            trk.route = path
            trk.route_index = 0
            trk.segment_progress = 0.0
        else:
            trk.status = "IDLE"
            trk.route = []

        self._log(
            "AUTOPILOT",
            "INFO",
            f"Resolved {inc.id} ({inc.asset_name}) by {trk.callsign} in {resp_ticks} ticks. Grid restored to NOMINAL.",
            {"incident_id": inc.id, "truck_id": trk.id},
        )

    def _record_kpis(self) -> None:
        pwr_assets = [a for a in self.assets.values() if a.domain == "POWER"]
        wtr_assets = [a for a in self.assets.values() if a.domain == "WATER"]
        pwr_stab = round(sum(a.health for a in pwr_assets) / max(1, len(pwr_assets)), 1)
        wtr_pres = round(sum(a.health for a in wtr_assets) / max(1, len(wtr_assets)), 1)
        self.telemetry_history.append(
            {
                "power_stability": pwr_stab,
                "water_pressure": wtr_pres,
                "active_incidents": len(self.incidents),
            }
        )

    def get_snapshot(self) -> Dict[str, object]:
        with self._lock:
            sorted_incidents = sorted(
                self.incidents.values(),
                key=lambda i: i.severity_score,
                reverse=True,
            )
            latest_kpi = self.telemetry_history[-1] if self.telemetry_history else {
                "power_stability": 100.0,
                "water_pressure": 100.0,
                "active_incidents": 0,
            }

            return {
                "meta": {
                    "tick": self.tick_count,
                    "offline_mode": True,
                    "autopilot_enabled": self.autopilot_enabled,
                    "autopilot_frozen": self.autopilot_frozen,
                    "auto_ambient_faults": self.auto_ambient_faults,
                    "speed_multiplier": self.speed_multiplier,
                    "paused": self.paused,
                    "map_width": MAP_WIDTH,
                    "map_height": MAP_HEIGHT,
                },
                "kpis": {
                    "power_stability": latest_kpi["power_stability"],
                    "water_pressure": latest_kpi["water_pressure"],
                    "active_incidents": len(sorted_incidents),
                    "resolved_total": self.total_resolved_count,
                    "avg_response_ticks": self.avg_response_ticks,
                    "trucks_active": sum(1 for t in self.trucks.values() if t.status in ("EN_ROUTE", "ON_SITE")),
                    "trucks_total": len(self.trucks),
                },
                "watchdog": {
                    "status": self.watchdog.status,
                    "health_score": self.watchdog.health_score,
                    "checks_run": self.watchdog.checks_run,
                    "false_positives_blocked": self.watchdog.false_positives_blocked,
                    "truck_failovers": self.watchdog.truck_failovers,
                    "autopilot_recoveries": self.watchdog.autopilot_recoveries,
                    "sla_interventions": self.watchdog.sla_interventions,
                    "last_latency_ms": self.watchdog.last_latency_ms,
                    "quarantined_sensors": sum(1 for s in self.sensors.values() if s.health_state == "QUARANTINED"),
                    "stalled_trucks": sum(1 for t in self.trucks.values() if t.status == "STALLED"),
                    "active_alerts": list(self.watchdog.active_alerts),
                },
                "telemetry_history": list(self.telemetry_history),
                "geo": self.geo_features,
                "nodes": [
                    {
                        "id": n.id,
                        "name": n.name,
                        "x": n.x,
                        "y": n.y,
                        "neighbors": list(n.neighbors.keys()),
                    }
                    for n in self.nodes.values()
                ],
                "facilities": [
                    {
                        "id": f.id,
                        "name": f.name,
                        "kind": f.kind,
                        "node_id": f.node_id,
                        "x": f.x,
                        "y": f.y,
                        "criticality": f.criticality,
                        "population": f.population,
                    }
                    for f in self.facilities.values()
                ],
                "assets": [
                    {
                        "id": a.id,
                        "name": a.name,
                        "domain": a.domain,
                        "x1": a.x1,
                        "y1": a.y1,
                        "x2": a.x2,
                        "y2": a.y2,
                        "capacity_label": a.capacity_label,
                        "critical_facilities": a.critical_facilities,
                        "population_served": a.population_served,
                        "status": a.status,
                        "health": a.health,
                    }
                    for a in self.assets.values()
                ],
                "sensors": [
                    {
                        "id": s.id,
                        "asset_id": s.asset_id,
                        "domain": s.domain,
                        "x": s.x,
                        "y": s.y,
                        "primary_val": s.primary_val,
                        "primary_baseline": s.primary_baseline,
                        "secondary_val": s.secondary_val,
                        "noise_val": s.noise_val,
                        "z_score": s.z_score,
                        "anomaly_score": s.anomaly_score,
                        "health_state": s.health_state,
                    }
                    for s in self.sensors.values()
                ],
                "incidents": [
                    {
                        "id": i.id,
                        "domain": i.domain,
                        "fault_type": i.fault_type,
                        "asset_id": i.asset_id,
                        "asset_name": i.asset_name,
                        "sensor_id": i.sensor_id,
                        "x": i.x,
                        "y": i.y,
                        "severity_score": i.severity_score,
                        "severity_tier": i.severity_tier,
                        "breakdown": i.breakdown,
                        "reasons": i.reasons,
                        "affected_population": i.affected_population,
                        "critical_facilities": i.critical_facilities,
                        "status": i.status,
                        "assigned_truck_id": i.assigned_truck_id,
                        "assigned_truck_callsign": self.trucks[i.assigned_truck_id].callsign
                        if i.assigned_truck_id and i.assigned_truck_id in self.trucks
                        else None,
                        "age_ticks": self.tick_count - i.detected_tick,
                        "confidence": i.confidence,
                    }
                    for i in sorted_incidents
                ],
                "resolved_recent": [
                    {
                        "id": r.id,
                        "domain": r.domain,
                        "asset_name": r.asset_name,
                        "severity_score": r.severity_score,
                        "severity_tier": r.severity_tier,
                    }
                    for r in list(self.resolved_incidents)[:6]
                ],
                "trucks": [
                    {
                        "id": t.id,
                        "callsign": t.callsign,
                        "specialty": t.specialty,
                        "x": t.x,
                        "y": t.y,
                        "status": t.status,
                        "assigned_incident_id": t.assigned_incident_id,
                        "route_coords": [{"x": self.nodes[nid].x, "y": self.nodes[nid].y} for nid in t.route]
                        if t.route
                        else [],
                        "route_index": t.route_index,
                        "repair_progress": round(t.repair_progress, 1),
                        "eta_seconds": t.eta_seconds,
                        "repairs_completed": t.repairs_completed,
                    }
                    for t in self.trucks.values()
                ],
                "logs": [
                    {
                        "id": l.id,
                        "tick": l.tick,
                        "timestamp": l.timestamp,
                        "source": l.source,
                        "level": l.level,
                        "message": l.message,
                    }
                    for l in list(self.logs)[:35]
                ],
            }
