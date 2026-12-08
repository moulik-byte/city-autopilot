"""Offline AI Anomaly Detector, Severity Triage Engine, and Autonomous Dispatcher."""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

from .city_map import find_shortest_path, nearest_node_to_point
from .models import GridAsset, Incident, RepairTruck, RoadNode, SensorNode

FACILITY_WEIGHTS = {
    "AIIMS Trauma Center": 1.00,
    "IP Estate Power Grid": 0.96,
    "Chandrawal Water Works": 0.95,
    "Okhla Water Treatment": 0.92,
    "Barakhamba Fire HQ": 0.92,
    "Patparganj 220kV Sub": 0.88,
    "Nehru Place Grid Sub": 0.85,
    "IIT Delhi Campus": 0.84,
    "Connaught Place Hub": 0.80,
    "Dhaula Kuan Cantonment": 0.76,
    "Chandni Chowk Heritage": 0.72,
    "Mayur Vihar Residential": 0.55,
}


class OfflineAIEngine:
    """Runs 100% locally without external APIs or cloud models."""

    def evaluate_sensors(
        self,
        sensors: Dict[str, SensorNode],
        assets: Dict[str, GridAsset],
    ) -> List[Tuple[SensorNode, float, str]]:
        """
        Compute EWMA + Z-score + multi-signal correlation for every online sensor.
        Returns list of (sensor, confidence, fault_type) candidates exceeding anomaly threshold.
        """
        candidates: List[Tuple[SensorNode, float, str]] = []

        for sensor in sensors.values():
            if sensor.health_state != "ONLINE":
                continue

            std = math.sqrt(max(sensor.ewma_var, 0.25))
            z = abs(sensor.primary_val - sensor.ewma_mean) / std
            sensor.z_score = round(z, 2)

            p_ratio = sensor.primary_val / max(sensor.primary_baseline, 1e-6)
            s_ratio = sensor.secondary_val / max(sensor.secondary_baseline, 1e-6)
            n_ratio = sensor.noise_val / max(sensor.noise_baseline, 1e-6)

            if sensor.domain == "POWER":
                # Broken line: sharp voltage sag + arc noise spike or current drop
                volt_drop = max(0.0, 1.0 - p_ratio)
                arc_spike = max(0.0, (n_ratio - 1.5) / 3.0)
                curr_anom = abs(1.0 - s_ratio)
                score = min(1.0, volt_drop * 0.65 + min(1.0, arc_spike) * 0.45 + min(0.5, curr_anom) * 0.20)
                fault_type = "BROKEN_POWER_LINE"
            else:
                # Leaking pipe: pressure drop + flow surge + acoustic leak hiss
                press_drop = max(0.0, 1.0 - p_ratio)
                flow_surge = max(0.0, s_ratio - 1.05)
                acoustic_spike = max(0.0, (n_ratio - 1.3) / 2.8)
                score = min(1.0, press_drop * 0.58 + min(1.0, flow_surge) * 0.35 + min(1.0, acoustic_spike) * 0.45)
                fault_type = "LEAKING_WATER_PIPE"

            sensor.anomaly_score = round(score, 3)

            # Update baseline only when telemetry looks nominal
            if score < 0.22 and z < 2.2:
                alpha = 0.08
                diff = sensor.primary_val - sensor.ewma_mean
                sensor.ewma_mean = (1 - alpha) * sensor.ewma_mean + alpha * sensor.primary_val
                sensor.ewma_var = (1 - alpha) * sensor.ewma_var + alpha * (diff * diff)

            if (score >= 0.50 or (abs(1.0 - p_ratio) >= 0.45 and z >= 4.0)) and z >= 3.0:
                confidence = round(min(0.99, 0.65 + score * 0.34), 2)
                candidates.append((sensor, confidence, fault_type))

        return candidates

    def score_incident(
        self,
        asset: GridAsset,
        escalation_level: float = 0.0,
        sla_boost: float = 0.0,
    ) -> Tuple[float, str, Dict[str, float], List[str]]:
        """Multi-factor transparent triage scoring (0-100)."""
        # 1. Life Safety (0-32): broken live lines carry higher immediate electrocution/fire hazard
        domain_mult = 1.0 if asset.domain == "POWER" else 0.78
        life_safety = min(32.0, asset.hazard_base * 30.0 * domain_mult + (2.0 if asset.domain == "POWER" else 0.0))

        # 2. Critical Infrastructure Impact (0-28)
        max_fac_w = 0.25
        for fac in asset.critical_facilities:
            max_fac_w = max(max_fac_w, FACILITY_WEIGHTS.get(fac, 0.5))
        fac_bonus = min(0.15, max(0, len(asset.critical_facilities) - 1) * 0.07)
        critical_infra = min(28.0, (max_fac_w + fac_bonus) * 25.0)

        # 3. Population Impact (0-20)
        pop_norm = min(1.0, asset.population_served / 20000.0) ** 0.65
        population_impact = round(pop_norm * 20.0, 1)

        # 4. Cascade & Escalation Risk (0-20)
        cascade_raw = asset.cascade_weight * 14.5 + min(6.0, escalation_level * 6.0) + min(4.0, sla_boost)
        cascade_escalation = min(20.0, cascade_raw)

        total = round(min(100.0, life_safety + critical_infra + population_impact + cascade_escalation), 1)

        if total >= 82.0:
            tier = "CRITICAL"
        elif total >= 65.0:
            tier = "HIGH"
        elif total >= 45.0:
            tier = "MEDIUM"
        else:
            tier = "LOW"

        breakdown = {
            "life_safety": round(life_safety, 1),
            "critical_infra": round(critical_infra, 1),
            "population_impact": round(population_impact, 1),
            "cascade_escalation": round(cascade_escalation, 1),
        }

        reasons: List[str] = []
        if asset.domain == "POWER":
            reasons.append("Live Arc / Electrocution Risk")
        else:
            reasons.append("Main Pressure Loss / Flooding")
        if asset.critical_facilities:
            reasons.append(f"Impacts {asset.critical_facilities[0]}")
        reasons.append(f"{asset.population_served:,} Residents")
        if escalation_level >= 0.3:
            reasons.append("Escalating Deterioration")
        if sla_boost >= 1.5:
            reasons.append("Watchdog SLA Boost")

        return total, tier, breakdown, reasons

    def select_best_truck(
        self,
        incident: Incident,
        trucks: Dict[str, RepairTruck],
        nodes: Dict[str, RoadNode],
        active_incidents: Dict[str, Incident],
    ) -> Optional[Tuple[RepairTruck, List[str], float, Optional[Incident]]]:
        """
        Choose the nearest compatible available truck via A* street distance.
        Also supports critical pre-emption if a CRITICAL incident has no idle truck.
        Returns (truck, route_nodes, distance, preempted_incident) or None.
        """
        target_node = incident.nearest_node_id or nearest_node_to_point(nodes, incident.x, incident.y)

        def is_compatible(truck: RepairTruck) -> bool:
            if truck.specialty == "HYBRID":
                return True
            return truck.specialty == incident.domain

        best_choice: Optional[Tuple[float, RepairTruck, List[str], float, Optional[Incident]]] = None

        # Pass 1: Look at IDLE or RETURNING healthy compatible trucks
        for truck in trucks.values():
            if not is_compatible(truck):
                continue
            if truck.status not in ("IDLE", "RETURNING"):
                continue

            start_node = truck.current_node_id
            path, dist = find_shortest_path(nodes, start_node, target_node)
            if not path:
                continue

            # Slight preference (12%) for dedicated specialty unit over HYBRID to keep hybrids flexible
            effective_cost = dist * (1.12 if truck.specialty == "HYBRID" else 1.0)
            if best_choice is None or effective_cost < best_choice[0]:
                best_choice = (effective_cost, truck, path, dist, None)

        if best_choice is not None:
            _, trk, path, dist, preempted = best_choice
            return trk, path, dist, preempted

        # Pass 2: Critical pre-emption — pull a compatible EN_ROUTE truck off a low-priority task
        if incident.severity_score >= 82.0:
            for truck in trucks.values():
                if not is_compatible(truck) or truck.status != "EN_ROUTE":
                    continue
                other_inc = active_incidents.get(truck.assigned_incident_id or "")
                if not other_inc or other_inc.severity_score >= 60.0:
                    continue
                if incident.severity_score - other_inc.severity_score < 22.0:
                    continue

                start_node = truck.current_node_id
                path, dist = find_shortest_path(nodes, start_node, target_node)
                if not path:
                    continue
                effective_cost = dist
                if best_choice is None or effective_cost < best_choice[0]:
                    best_choice = (effective_cost, truck, path, dist, other_inc)

        if best_choice is not None:
            _, trk, path, dist, preempted = best_choice
            return trk, path, dist, preempted

        return None
