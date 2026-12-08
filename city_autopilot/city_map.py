"""Real-world New Delhi / NCR geographic road network, Yamuna geometry, and utility grids."""

from __future__ import annotations

import heapq
import math
from typing import Dict, List, Optional, Tuple

from .models import Facility, GridAsset, RepairTruck, RoadNode, SensorNode

# Canvas projection dimensions
MAP_WIDTH = 1200.0
MAP_HEIGHT = 780.0

# Authentic Delhi geographic bounding box (Lat: 28.535..28.710, Lon: 77.145..77.310)
LAT_MIN = 28.535
LAT_MAX = 28.710
LON_MIN = 77.145
LON_MAX = 77.310

PAD_X = 56.0
PAD_Y = 44.0


def project_latlon(lat: float, lon: float) -> Tuple[float, float]:
    """Equirectangular projection corrected for Delhi's ~28.6N latitude."""
    u = (lon - LON_MIN) / (LON_MAX - LON_MIN)
    v = (LAT_MAX - lat) / (LAT_MAX - LAT_MIN)
    x = PAD_X + u * (MAP_WIDTH - 2 * PAD_X)
    y = PAD_Y + v * (MAP_HEIGHT - 2 * PAD_Y)
    return round(x, 1), round(y, 1)


def get_delhi_geo_features() -> Dict[str, object]:
    """Static offline cartographic layers for Delhi (Yamuna river, greenbelts, district labels)."""
    yamuna_center = [
        (28.712, 77.232),
        (28.695, 77.236),
        (28.678, 77.241),
        (28.662, 77.249),
        (28.646, 77.254),
        (28.629, 77.258),
        (28.610, 77.265),
        (28.591, 77.269),
        (28.571, 77.283),
        (28.548, 77.299),
        (28.533, 77.306),
    ]

    central_ridge = [
        (28.648, 77.185),
        (28.636, 77.196),
        (28.618, 77.187),
        (28.597, 77.172),
        (28.587, 77.159),
        (28.606, 77.154),
        (28.631, 77.167),
    ]

    north_ridge = [
        (28.695, 77.211),
        (28.686, 77.221),
        (28.672, 77.215),
        (28.681, 77.204),
    ]

    kartavya_greens = [
        (28.618, 77.208),
        (28.617, 77.236),
        (28.607, 77.236),
        (28.608, 77.208),
    ]

    sanjay_van = [
        (28.544, 77.178),
        (28.544, 77.193),
        (28.536, 77.191),
        (28.536, 77.176),
    ]

    district_labels = [
        ("CIVIL LINES", 28.683, 77.222),
        ("OLD DELHI", 28.658, 77.231),
        ("KAROL BAGH", 28.652, 77.186),
        ("CONNAUGHT PLACE", 28.633, 77.216),
        ("LAXMI NAGAR", 28.635, 77.284),
        ("CHANAKYAPURI", 28.597, 77.188),
        ("INDIA GATE", 28.613, 77.231),
        ("MAYUR VIHAR", 28.608, 77.295),
        ("LAJPAT NAGAR", 28.569, 77.243),
        ("HAUZ KHAS", 28.550, 77.200),
        ("NEHRU PLACE", 28.548, 77.253),
        ("OKHLA", 28.545, 77.284),
    ]

    bridges = [
        ("Wazirabad Barrage", (28.705, 77.228), (28.703, 77.244)),
        ("Old Iron Bridge", (28.662, 77.243), (28.661, 77.260)),
        ("Vikas Marg / ITO", (28.628, 77.249), (28.631, 77.272)),
        ("Nizamuddin Bridge", (28.591, 77.258), (28.597, 77.282)),
        ("DND Flyway", (28.574, 77.267), (28.583, 77.293)),
    ]

    return {
        "yamuna_line": [project_latlon(lat, lon) for lat, lon in yamuna_center],
        "parks": [
            [project_latlon(lat, lon) for lat, lon in central_ridge],
            [project_latlon(lat, lon) for lat, lon in north_ridge],
            [project_latlon(lat, lon) for lat, lon in kartavya_greens],
            [project_latlon(lat, lon) for lat, lon in sanjay_van],
        ],
        "district_labels": [
            {"name": name, "x": project_latlon(lat, lon)[0], "y": project_latlon(lat, lon)[1]}
            for name, lat, lon in district_labels
        ],
        "bridges": [
            {
                "name": name,
                "p1": project_latlon(p1[0], p1[1]),
                "p2": project_latlon(p2[0], p2[1]),
            }
            for name, p1, p2 in bridges
        ],
    }


def build_city_topology() -> Tuple[
    Dict[str, RoadNode],
    Dict[str, Facility],
    Dict[str, GridAsset],
    Dict[str, SensorNode],
    Dict[str, RepairTruck],
]:
    """Construct authentic Delhi road junctions, landmarks, power lines, water mains, and fleet."""
    junction_specs = [
        # North & Old Delhi
        ("WAZ", "Wazirabad Barrage", 28.704, 77.229),
        ("CIV", "Civil Lines", 28.681, 77.224),
        ("CHW", "Chandrawal WTP", 28.674, 77.213),
        ("KSH", "Kashmere Gate ISBT", 28.667, 77.229),
        ("SHD", "Shastri Park (East)", 28.669, 77.266),
        ("RED", "Red Fort / Chandni Chowk", 28.656, 77.241),
        ("DEL", "Delhi Gate / Daryaganj", 28.641, 77.241),
        # West / Central Delhi
        ("PAT", "Patel Nagar", 28.651, 77.167),
        ("KAR", "Karol Bagh", 28.651, 77.190),
        ("PAJ", "Paharganj / New Delhi Stn", 28.643, 77.219),
        ("NAR", "Naraina Vihar", 28.628, 77.149),
        ("CP", "Connaught Place (Rajiv Chowk)", 28.6315, 77.2167),
        ("MND", "Mandi House", 28.625, 77.234),
        ("ITO", "ITO / IP Power Estate", 28.628, 77.248),
        # Trans-Yamuna (East Delhi)
        ("LAX", "Laxmi Nagar", 28.631, 77.278),
        ("PRT", "Preet Vihar", 28.641, 77.295),
        ("AKD", "Akshardham Crossing", 28.613, 77.277),
        ("MAY", "Mayur Vihar Ph-1", 28.606, 77.296),
        # Lutyens / Diplomatic / Central South
        ("IND", "India Gate Circle", 28.6129, 77.2295),
        ("KRT", "Kartavya Path / Central Sec", 28.614, 77.211),
        ("DHK", "Dhaula Kuan", 28.592, 77.162),
        ("CHN", "Chanakyapuri", 28.598, 77.189),
        ("LOD", "Lodhi Road / Khan Mkt", 28.596, 77.224),
        ("NIZ", "Nizamuddin / Barapullah", 28.589, 77.251),
        ("SKK", "Sarai Kale Khan", 28.589, 77.260),
        # South Delhi
        ("VSN", "Vasant Vihar", 28.559, 77.162),
        ("RKP", "RK Puram", 28.566, 77.183),
        ("AIM", "AIIMS / Safdarjung", 28.5672, 77.2100),
        ("MOL", "Moolchand / South Ext", 28.566, 77.233),
        ("LAJ", "Lajpat Nagar", 28.568, 77.244),
        ("ASH", "Ashram Chowk", 28.571, 77.259),
        ("IIT", "IIT Delhi / Hauz Khas", 28.546, 77.193),
        ("CHB", "Chirag Delhi", 28.541, 77.227),
        ("NEH", "Nehru Place", 28.549, 77.252),
        ("OKH", "Okhla Industrial / WTP", 28.546, 77.283),
    ]

    nodes: Dict[str, RoadNode] = {}
    for nid, name, lat, lon in junction_specs:
        x, y = project_latlon(lat, lon)
        nodes[nid] = RoadNode(id=nid, name=name, x=x, y=y)

    road_edges = [
        ("WAZ", "CIV"), ("CIV", "CHW"), ("CIV", "KSH"), ("CHW", "KAR"),
        ("KSH", "RED"), ("KSH", "SHD"), ("RED", "DEL"), ("DEL", "ITO"),
        ("DEL", "MND"), ("SHD", "PRT"), ("SHD", "LAX"), ("PRT", "LAX"),
        ("ITO", "LAX"), ("LAX", "AKD"), ("AKD", "MAY"), ("PRT", "MAY"),
        ("SKK", "AKD"), ("SKK", "MAY"), ("NIZ", "SKK"), ("ASH", "SKK"),
        ("ASH", "OKH"), ("LAJ", "ASH"), ("NEH", "OKH"), ("LAJ", "NEH"),
        ("CHB", "NEH"), ("IIT", "CHB"), ("AIM", "CHB"), ("AIM", "MOL"),
        ("MOL", "LAJ"), ("RKP", "AIM"), ("VSN", "RKP"), ("RKP", "IIT"),
        ("DHK", "VSN"), ("DHK", "NAR"), ("NAR", "PAT"), ("PAT", "KAR"),
        ("KAR", "PAJ"), ("PAJ", "CP"), ("KAR", "CP"), ("CP", "MND"),
        ("MND", "ITO"), ("CP", "KRT"), ("KRT", "IND"), ("MND", "IND"),
        ("IND", "LOD"), ("LOD", "NIZ"), ("KRT", "CHN"), ("CHN", "DHK"),
        ("CHN", "LOD"), ("CHN", "AIM"), ("LOD", "MOL"), ("LOD", "AIM"),
        ("NIZ", "ASH"), ("PAJ", "RED"), ("NAR", "KAR"),
    ]

    for a, b in road_edges:
        na, nb = nodes[a], nodes[b]
        dist = math.hypot(nb.x - na.x, nb.y - na.y)
        na.neighbors[b] = dist
        nb.neighbors[a] = dist

    facility_specs = [
        ("FAC_AIIMS", "AIIMS Trauma Center", "HOSPITAL", "AIM", 1.00, 16500),
        ("FAC_IP", "IP Estate Power Grid", "POWER_PLANT", "ITO", 0.96, 42000),
        ("FAC_CHW", "Chandrawal Water Works", "WATER_PLANT", "CHW", 0.95, 38000),
        ("FAC_OKH", "Okhla Water Treatment", "WATER_PLANT", "OKH", 0.92, 31000),
        ("FAC_CP", "Connaught Place Hub", "COMMERCIAL", "CP", 0.85, 28000),
        ("FAC_FIRE", "Barakhamba Fire HQ", "FIRE_STATION", "MND", 0.92, 6500),
        ("FAC_IIT", "IIT Delhi Campus", "SCHOOL", "IIT", 0.86, 14000),
        ("FAC_SUB_E", "Patparganj 220kV Sub", "SUBSTATION", "LAX", 0.90, 34000),
        ("FAC_SUB_S", "Nehru Place Grid Sub", "SUBSTATION", "NEH", 0.87, 26000),
        ("FAC_OLD", "Chandni Chowk Heritage", "RESIDENTIAL", "RED", 0.78, 32000),
        ("FAC_MAY", "Mayur Vihar Residential", "RESIDENTIAL", "MAY", 0.70, 29000),
        ("FAC_DHK", "Dhaula Kuan Cantonment", "COMMERCIAL", "DHK", 0.80, 18000),
    ]

    facilities: Dict[str, Facility] = {}
    for fid, name, kind, nid, crit, pop in facility_specs:
        n = nodes[nid]
        facilities[fid] = Facility(
            id=fid,
            name=name,
            kind=kind,
            node_id=nid,
            x=n.x,
            y=n.y,
            criticality=crit,
            population=pop,
        )

    power_specs = [
        ("PWR_01", "220kV IP Estate - Mandi House Trunk", "ITO", "MND", "220 kV", ["IP Estate Power Grid", "Barakhamba Fire HQ"], 24000, 0.94, 0.92),
        ("PWR_02", "66kV Connaught Place Loop", "MND", "CP", "66 kV", ["Connaught Place Hub", "Barakhamba Fire HQ"], 21000, 0.88, 0.86),
        ("PWR_03", "66kV Yamuna ITO - Laxmi Nagar", "ITO", "LAX", "66 kV", ["IP Estate Power Grid", "Patparganj 220kV Sub"], 29000, 0.91, 0.88),
        ("PWR_04", "33kV Central Secretariat - India Gate", "KRT", "IND", "33 kV", ["Connaught Place Hub"], 15000, 0.82, 0.84),
        ("PWR_05", "66kV Lodhi - AIIMS Trauma Feeder", "LOD", "AIM", "66 kV", ["AIIMS Trauma Center"], 18500, 0.97, 0.96),
        ("PWR_06", "33kV Chanakyapuri - AIIMS Tie", "CHN", "AIM", "33 kV", ["AIIMS Trauma Center"], 14000, 0.92, 0.90),
        ("PWR_07", "66kV AIIMS - IIT Hauz Khas Line", "AIM", "IIT", "66 kV", ["AIIMS Trauma Center", "IIT Delhi Campus"], 16000, 0.86, 0.85),
        ("PWR_08", "66kV Moolchand - Nehru Place Bus", "MOL", "NEH", "66 kV", ["Nehru Place Grid Sub"], 22000, 0.82, 0.82),
        ("PWR_09", "33kV Ashram - Sarai Kale Khan", "ASH", "SKK", "33 kV", [], 13500, 0.72, 0.78),
        ("PWR_10", "66kV Trans-Yamuna Akshardham - Mayur", "AKD", "MAY", "66 kV", ["Patparganj 220kV Sub", "Mayur Vihar Residential"], 26000, 0.80, 0.80),
        ("PWR_11", "33kV Old Delhi - Kashmere Gate", "RED", "KSH", "33 kV", ["Chandni Chowk Heritage"], 23000, 0.78, 0.83),
        ("PWR_12", "33kV Karol Bagh - Connaught Radial", "KAR", "CP", "33 kV", ["Connaught Place Hub"], 19500, 0.76, 0.80),
        ("PWR_13", "66kV Dhaula Kuan - Naraina Express", "DHK", "NAR", "66 kV", ["Dhaula Kuan Cantonment"], 14500, 0.72, 0.76),
        ("PWR_14", "33kV Okhla Industrial Feeder", "NEH", "OKH", "33 kV", ["Nehru Place Grid Sub", "Okhla Water Treatment"], 17500, 0.84, 0.82),
        ("PWR_15", "33kV Civil Lines - Wazirabad", "CIV", "WAZ", "33 kV", [], 11000, 0.65, 0.74),
    ]

    water_specs = [
        ("WTR_01", "1200mm Chandrawal - Civil Lines Trunk", "CHW", "CIV", "1200 mm", ["Chandrawal Water Works"], 34000, 0.96, 0.76),
        ("WTR_02", "1000mm Chandrawal - Karol Bagh Main", "CHW", "KAR", "1000 mm", ["Chandrawal Water Works"], 24000, 0.86, 0.72),
        ("WTR_03", "900mm Old Delhi Heritage Main", "KSH", "RED", "900 mm", ["Chandni Chowk Heritage"], 27000, 0.82, 0.70),
        ("WTR_04", "900mm New Delhi - Connaught Supply", "PAJ", "CP", "900 mm", ["Connaught Place Hub"], 21000, 0.80, 0.68),
        ("WTR_05", "1000mm Lutyens - India Gate Main", "IND", "LOD", "1000 mm", ["Barakhamba Fire HQ"], 16000, 0.78, 0.66),
        ("WTR_06", "1100mm AIIMS - Safdarjung Arterial", "LOD", "AIM", "1100 mm", ["AIIMS Trauma Center"], 19500, 0.96, 0.82),
        ("WTR_07", "800mm Chanakyapuri Diplomatic Main", "CHN", "DHK", "800 mm", ["Dhaula Kuan Cantonment"], 13000, 0.72, 0.62),
        ("WTR_08", "900mm Okhla - Nehru Place Trunk", "OKH", "NEH", "900 mm", ["Okhla Water Treatment", "Nehru Place Grid Sub"], 25000, 0.88, 0.74),
        ("WTR_09", "800mm Lajpat Nagar - Ashram Main", "LAJ", "ASH", "800 mm", [], 18000, 0.70, 0.62),
        ("WTR_10", "750mm Hauz Khas - IIT Campus Pipe", "AIM", "IIT", "750 mm", ["IIT Delhi Campus"], 15000, 0.76, 0.66),
        ("WTR_11", "900mm Sonia Vihar - Laxmi Nagar Line", "SHD", "LAX", "900 mm", ["Patparganj 220kV Sub"], 26000, 0.80, 0.68),
        ("WTR_12", "750mm Mayur Vihar Distribution Main", "AKD", "MAY", "750 mm", ["Mayur Vihar Residential"], 21000, 0.68, 0.60),
        ("WTR_13", "700mm RK Puram - Vasant Vihar Pipe", "RKP", "VSN", "700 mm", [], 14500, 0.62, 0.56),
        ("WTR_14", "800mm Nizamuddin - Barapullah Pipe", "NIZ", "SKK", "800 mm", [], 12500, 0.58, 0.54),
        ("WTR_15", "700mm Patel Nagar - Naraina Main", "PAT", "NAR", "700 mm", [], 13500, 0.60, 0.56),
    ]

    assets: Dict[str, GridAsset] = {}
    sensors: Dict[str, SensorNode] = {}

    def register_asset(spec: Tuple, domain: str) -> None:
        aid, name, na, nb, cap, crit_facs, pop, cascade_w, hazard_b = spec
        node_a, node_b = nodes[na], nodes[nb]
        offset = -4.5 if domain == "POWER" else 4.5
        dx = node_b.x - node_a.x
        dy = node_b.y - node_a.y
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length * offset, dx / length * offset

        asset = GridAsset(
            id=aid,
            name=name,
            domain=domain,
            node_a=na,
            node_b=nb,
            x1=round(node_a.x + nx, 1),
            y1=round(node_a.y + ny, 1),
            x2=round(node_b.x + nx, 1),
            y2=round(node_b.y + ny, 1),
            capacity_label=cap,
            critical_facilities=crit_facs,
            population_served=pop,
            cascade_weight=cascade_w,
            hazard_base=hazard_b,
        )
        assets[aid] = asset

        mx, my = asset.midpoint
        if domain == "POWER":
            p_base, s_base, n_base = 66.0, 260.0, 12.0
        else:
            p_base, s_base, n_base = 64.0, 165.0, 18.0

        sid = f"SNS_{aid}"
        sensors[sid] = SensorNode(
            id=sid,
            asset_id=aid,
            domain=domain,
            label=f"{aid} Telemetry",
            x=round(mx, 1),
            y=round(my, 1),
            primary_val=p_base,
            primary_baseline=p_base,
            secondary_val=s_base,
            secondary_baseline=s_base,
            noise_val=n_base,
            noise_baseline=n_base,
            ewma_mean=p_base,
            ewma_var=1.5,
        )

    for s in power_specs:
        register_asset(s, "POWER")
    for s in water_specs:
        register_asset(s, "WATER")

    all_assets = list(assets.values())
    for a in all_assets:
        for b in all_assets:
            if a.id == b.id or a.domain != b.domain:
                continue
            if a.node_a in (b.node_a, b.node_b) or a.node_b in (b.node_a, b.node_b):
                a.neighbor_assets.append(b.id)

    truck_specs = [
        ("TRK_V1", "BSES-01", "POWER", "CP", 22.0),
        ("TRK_V2", "BSES-02", "POWER", "LAX", 22.0),
        ("TRK_H1", "DJB-01", "WATER", "KAR", 21.0),
        ("TRK_H2", "DJB-02", "WATER", "NEH", 21.0),
        ("TRK_O1", "RAPID-01", "HYBRID", "IND", 24.0),
        ("TRK_O2", "RAPID-02", "HYBRID", "KSH", 23.0),
    ]

    trucks: Dict[str, RepairTruck] = {}
    for tid, callsign, spec, nid, spd in truck_specs:
        n = nodes[nid]
        trucks[tid] = RepairTruck(
            id=tid,
            callsign=callsign,
            specialty=spec,
            home_node_id=nid,
            current_node_id=nid,
            x=n.x,
            y=n.y,
            speed=spd,
            last_progress_pos=(n.x, n.y),
        )

    return nodes, facilities, assets, sensors, trucks


def find_shortest_path(
    nodes: Dict[str, RoadNode], start_id: str, goal_id: str
) -> Tuple[List[str], float]:
    """A* shortest path along the Delhi street network."""
    if start_id == goal_id:
        return [start_id], 0.0
    if start_id not in nodes or goal_id not in nodes:
        return [], float("inf")

    goal_node = nodes[goal_id]
    open_heap: List[Tuple[float, str]] = [(0.0, start_id)]
    came_from: Dict[str, Optional[str]] = {start_id: None}
    g_score: Dict[str, float] = {start_id: 0.0}

    while open_heap:
        _, current = heapq.heappop(open_heap)
        if current == goal_id:
            path: List[str] = []
            cur: Optional[str] = goal_id
            while cur is not None:
                path.append(cur)
                cur = came_from[cur]
            path.reverse()
            return path, g_score[goal_id]

        cur_node = nodes[current]
        for nb_id, edge_dist in cur_node.neighbors.items():
            tentative = g_score[current] + edge_dist
            if tentative < g_score.get(nb_id, float("inf")):
                came_from[nb_id] = current
                g_score[nb_id] = tentative
                nb_node = nodes[nb_id]
                h = math.hypot(goal_node.x - nb_node.x, goal_node.y - nb_node.y)
                heapq.heappush(open_heap, (tentative + h, nb_id))

    return [], float("inf")


def nearest_node_to_point(nodes: Dict[str, RoadNode], x: float, y: float) -> str:
    best_id = ""
    best_d = float("inf")
    for nid, n in nodes.items():
        d = math.hypot(n.x - x, n.y - y)
        if d < best_d:
            best_d = d
            best_id = nid
    return best_id
