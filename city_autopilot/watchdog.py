"""Smart AI Watchdog: independent safety, sensor-integrity, and self-healing supervisor."""

from __future__ import annotations

import math
import time
from typing import Callable, Dict, List, Optional

from .models import GridAsset, Incident, LogEntry, RepairTruck, SensorNode


class SmartAIWatchdog:
    """Supervises the AI Autopilot, validates sensor sanity, prevents stalls, and self-heals."""

    def __init__(self) -> None:
        self.status: str = "ARMED"  # ARMED | INTERVENING | DEGRADED
        self.health_score: float = 100.0
        self.checks_run: int = 0
        self.false_positives_blocked: int = 0
        self.truck_failovers: int = 0
        self.autopilot_recoveries: int = 0
        self.sla_interventions: int = 0
        self.last_autopilot_tick: int = 0
        self.last_autopilot_ts: float = time.time()
        self.last_latency_ms: float = 1.2
        self.active_alerts: List[str] = []

    def record_autopilot_heartbeat(self, tick: int, latency_ms: float) -> None:
        self.last_autopilot_tick = tick
        self.last_autopilot_ts = time.time()
        self.last_latency_ms = round(latency_ms, 2)

    def validate_sensor_integrity(
        self,
        sensor: SensorNode,
        assets: Dict[str, GridAsset],
        sensors: Dict[str, SensorNode],
        tick: int,
        log_fn: Callable[[str, str, str, Optional[dict]], None],
    ) -> bool:
        """
        Cross-validate an anomalous sensor against multi-channel physics and neighbor nodes.
        Returns True if the anomaly is physically credible; False if quarantined as a glitch.
        """
        if sensor.health_state == "QUARANTINED":
            return False

        p_ratio = sensor.primary_val / max(sensor.primary_baseline, 1e-6)
        s_ratio = sensor.secondary_val / max(sensor.secondary_baseline, 1e-6)
        n_ratio = sensor.noise_val / max(sensor.noise_baseline, 1e-6)

        # Rule 1: Multi-channel physical corroboration.
        # A genuine broken line or pipe leak must perturb secondary flow/current OR acoustic/arc noise.
        primary_deviation = abs(1.0 - p_ratio)
        secondary_deviation = abs(1.0 - s_ratio)
        noise_elevation = max(0.0, n_ratio - 1.0)

        uncorroborated = (
            primary_deviation >= 0.40
            and secondary_deviation < 0.08
            and noise_elevation < 0.25
        )

        # Rule 2: Neighbor topology cross-check.
        # Real grid faults cause at least slight sympathetic ripple on >=1 connected neighbor asset.
        asset = assets.get(sensor.asset_id)
        neighbor_ripple = False
        if asset and asset.neighbor_assets:
            for nb_aid in asset.neighbor_assets:
                nb_sns = sensors.get(f"SNS_{nb_aid}")
                if nb_sns and nb_sns.health_state == "ONLINE":
                    nb_p_dev = abs(nb_sns.primary_val - nb_sns.primary_baseline) / max(nb_sns.primary_baseline, 1e-6)
                    nb_s_dev = abs(nb_sns.secondary_val - nb_sns.secondary_baseline) / max(nb_sns.secondary_baseline, 1e-6)
                    if nb_p_dev > 0.035 or nb_s_dev > 0.04:
                        neighbor_ripple = True
                        break
        else:
            neighbor_ripple = True  # No neighbors to contradict

        if uncorroborated or (primary_deviation >= 0.55 and not neighbor_ripple and noise_elevation < 0.45):
            sensor.health_state = "QUARANTINED"
            sensor.quarantine_ticks = 16
            sensor.injected_fault = None
            sensor.primary_val = sensor.primary_baseline
            sensor.secondary_val = sensor.secondary_baseline
            sensor.noise_val = sensor.noise_baseline
            sensor.anomaly_score = 0.0
            sensor.z_score = 0.0
            self.false_positives_blocked += 1
            self.status = "INTERVENING"
            self.active_alerts.append(f"Sensor {sensor.id} quarantined (uncorroborated glitch)")
            log_fn(
                "WATCHDOG",
                "WARN",
                f"Blocked false positive on {sensor.id} ({asset.name if asset else sensor.asset_id}): "
                f"uncorroborated single-channel spike with zero neighbor grid ripple. Sensor quarantined.",
                {"sensor_id": sensor.id, "asset_id": sensor.asset_id, "tick": tick},
            )
            return False

        return True

    def supervise(
        self,
        tick: int,
        autopilot_enabled: bool,
        autopilot_frozen: bool,
        sensors: Dict[str, SensorNode],
        trucks: Dict[str, RepairTruck],
        incidents: Dict[str, Incident],
        unfreeze_autopilot_fn: Callable[[], None],
        log_fn: Callable[[str, str, str, Optional[dict]], None],
    ) -> Dict[str, object]:
        """Run all Watchdog checks on the current tick."""
        self.checks_run += 1
        self.active_alerts = []
        intervened = False

        # 1. Sensor quarantine countdown & auto-recalibration
        for sns in sensors.values():
            if sns.health_state == "QUARANTINED":
                sns.quarantine_ticks -= 1
                if sns.quarantine_ticks <= 0:
                    sns.health_state = "ONLINE"
                    sns.ewma_mean = sns.primary_baseline
                    sns.ewma_var = 1.5
                    log_fn(
                        "WATCHDOG",
                        "INFO",
                        f"Recalibrated and restored sensor {sns.id} back to ONLINE telemetry.",
                        {"sensor_id": sns.id},
                    )

        # 2. Autopilot heartbeat supervision
        if autopilot_enabled and (autopilot_frozen or (tick - self.last_autopilot_tick > 2)):
            intervened = True
            self.autopilot_recoveries += 1
            self.active_alerts.append("Autopilot heartbeat stall detected -> Auto-Restarted")
            log_fn(
                "WATCHDOG",
                "RECOVERY",
                f"Autopilot heartbeat stalled at tick {self.last_autopilot_tick} (current {tick}). "
                f"Watchdog reset inference loop and restored autonomous dispatch.",
                {"recovered_at_tick": tick},
            )
            unfreeze_autopilot_fn()

        # 3. Truck stall & failover guard
        for trk in trucks.values():
            if trk.status == "STALLED":
                intervened = True
                if trk.assigned_incident_id:
                    inc = incidents.get(trk.assigned_incident_id)
                    if inc and inc.status in ("DISPATCHED", "IN_PROGRESS"):
                        inc.status = "DETECTED"
                        inc.assigned_truck_id = None
                        inc.sla_boost = min(4.0, inc.sla_boost + 1.5)
                        self.truck_failovers += 1
                        self.active_alerts.append(f"{trk.callsign} stalled -> Re-queuing {inc.asset_name}")
                        log_fn(
                            "WATCHDOG",
                            "RECOVERY",
                            f"Unit {trk.callsign} mechanical stall detected while serving {inc.asset_name}. "
                            f"Released incident {inc.id} for immediate nearest-truck failover.",
                            {"truck_id": trk.id, "incident_id": inc.id},
                        )
                    trk.assigned_incident_id = None
                    trk.route = []
                    trk.route_index = 0
                    trk.segment_progress = 0.0

                trk.stalled_counter -= 1
                if trk.stalled_counter <= 0:
                    trk.status = "IDLE"
                    trk.stall_ticks = 0
                    log_fn(
                        "WATCHDOG",
                        "INFO",
                        f"Unit {trk.callsign} cleared self-diagnostics and returned to IDLE pool.",
                        {"truck_id": trk.id},
                    )
            elif trk.status == "EN_ROUTE":
                moved = math.hypot(trk.x - trk.last_progress_pos[0], trk.y - trk.last_progress_pos[1])
                if moved < 0.2:
                    trk.stall_ticks += 1
                else:
                    trk.stall_ticks = 0
                    trk.last_progress_pos = (trk.x, trk.y)

                if trk.stall_ticks >= 5:
                    trk.status = "STALLED"
                    trk.stalled_counter = 12

        # 4. SLA Starvation & Priority Inversion Guard
        for inc in incidents.values():
            if inc.status == "DETECTED":
                wait_ticks = tick - inc.detected_tick
                if wait_ticks >= 10 and inc.sla_boost < 4.0:
                    old_boost = inc.sla_boost
                    inc.sla_boost = min(4.0, round(inc.sla_boost + 0.5, 1))
                    if old_boost == 0.0:
                        self.sla_interventions += 1
                        self.active_alerts.append(f"SLA aging boost applied to {inc.id}")
                        log_fn(
                            "WATCHDOG",
                            "WARN",
                            f"Incident {inc.id} ({inc.asset_name}) waiting {wait_ticks} ticks unassigned; "
                            f"applying SLA priority boost.",
                            {"incident_id": inc.id, "wait_ticks": wait_ticks},
                        )

        self.status = "INTERVENING" if intervened or self.active_alerts else "ARMED"

        # Compute Watchdog system confidence / health score
        quarantined_cnt = sum(1 for s in sensors.values() if s.health_state == "QUARANTINED")
        stalled_cnt = sum(1 for t in trucks.values() if t.status == "STALLED")
        penalty = quarantined_cnt * 2.5 + stalled_cnt * 6.0 + (8.0 if autopilot_frozen else 0.0)
        self.health_score = round(max(60.0, 100.0 - penalty), 1)

        return {
            "status": self.status,
            "health_score": self.health_score,
            "checks_run": self.checks_run,
            "false_positives_blocked": self.false_positives_blocked,
            "truck_failovers": self.truck_failovers,
            "autopilot_recoveries": self.autopilot_recoveries,
            "sla_interventions": self.sla_interventions,
            "last_latency_ms": self.last_latency_ms,
            "quarantined_sensors": quarantined_cnt,
            "stalled_trucks": stalled_cnt,
            "active_alerts": list(self.active_alerts),
        }
