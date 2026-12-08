"""Core domain models for the Offline City Maintenance AI Autopilot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class RoadNode:
    id: str
    name: str
    x: float
    y: float
    neighbors: Dict[str, float] = field(default_factory=dict)  # neighbor_id -> distance


@dataclass
class Facility:
    id: str
    name: str
    kind: str  # HOSPITAL, POWER_PLANT, WATER_PLANT, SCHOOL, FIRE_STATION, SUBSTATION, COMMERCIAL, RESIDENTIAL
    node_id: str
    x: float
    y: float
    criticality: float  # 0.0 - 1.0
    population: int


@dataclass
class GridAsset:
    id: str
    name: str
    domain: str  # POWER | WATER
    node_a: str
    node_b: str
    x1: float
    y1: float
    x2: float
    y2: float
    capacity_label: str
    critical_facilities: List[str]
    population_served: int
    cascade_weight: float  # 0.0 - 1.0
    hazard_base: float  # 0.0 - 1.0
    status: str = "NOMINAL"  # NOMINAL | DEGRADED | FAULTED
    health: float = 100.0
    neighbor_assets: List[str] = field(default_factory=list)

    @property
    def midpoint(self) -> Tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)


@dataclass
class SensorNode:
    id: str
    asset_id: str
    domain: str  # POWER | WATER
    label: str
    x: float
    y: float
    # Power metrics: voltage_kv, load_amp, arc_db | Water metrics: pressure_psi, flow_lps, acoustic_db
    primary_val: float
    primary_baseline: float
    secondary_val: float
    secondary_baseline: float
    noise_val: float
    noise_baseline: float
    ewma_mean: float
    ewma_var: float
    z_score: float = 0.0
    anomaly_score: float = 0.0
    health_state: str = "ONLINE"  # ONLINE | QUARANTINED | FAULTY
    quarantine_ticks: int = 0
    injected_fault: Optional[str] = None  # None | REAL_BREAK | REAL_LEAK | GLITCH


@dataclass
class Incident:
    id: str
    domain: str  # POWER | WATER
    fault_type: str  # BROKEN_POWER_LINE | LEAKING_WATER_PIPE
    asset_id: str
    asset_name: str
    sensor_id: str
    nearest_node_id: str
    x: float
    y: float
    severity_score: float
    severity_tier: str  # CRITICAL | HIGH | MEDIUM | LOW
    breakdown: Dict[str, float]
    reasons: List[str]
    affected_population: int
    critical_facilities: List[str]
    status: str = "DETECTED"  # DETECTED | DISPATCHED | IN_PROGRESS | RESOLVED
    assigned_truck_id: Optional[str] = None
    detected_tick: int = 0
    detected_ts: float = 0.0
    dispatched_ts: Optional[float] = None
    resolved_ts: Optional[float] = None
    escalation_level: float = 0.0
    sla_boost: float = 0.0
    confidence: float = 0.95


@dataclass
class RepairTruck:
    id: str
    callsign: str
    specialty: str  # POWER | WATER | HYBRID
    home_node_id: str
    current_node_id: str
    x: float
    y: float
    speed: float  # map units per tick
    status: str = "IDLE"  # IDLE | EN_ROUTE | ON_SITE | RETURNING | STALLED
    assigned_incident_id: Optional[str] = None
    route: List[str] = field(default_factory=list)
    route_index: int = 0
    segment_progress: float = 0.0
    repair_progress: float = 0.0
    eta_seconds: float = 0.0
    stall_ticks: int = 0
    last_progress_pos: Tuple[float, float] = (0.0, 0.0)
    stalled_counter: int = 0
    repairs_completed: int = 0


@dataclass
class LogEntry:
    id: str
    timestamp: float
    tick: int
    source: str  # AUTOPILOT | WATCHDOG | DISPATCH | SYSTEM
    level: str  # INFO | WARN | CRITICAL | RECOVERY
    message: str
    meta: Dict[str, object] = field(default_factory=dict)
