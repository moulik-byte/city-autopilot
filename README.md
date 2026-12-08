# DELHI GRID OPS — Offline City Maintenance AI Autopilot

An autonomous, 100% offline **New Delhi** infrastructure monitoring and dispatch control room powered solely by Python's standard library, local SQLite persistence, and zero-dependency HTML5 Canvas/JS cartography.

## Key Capabilities

1. **Real Delhi Geographic Map (`city_autopilot/city_map.py`)**:
   - Projects authentic Delhi lat/lon coordinates (`28.535°N–28.710°N`, `77.145°E–77.310°E`) offline, including the **Yamuna River** & bridges, **Central & North Ridge**, **Kartavya Path**, and 35 major Delhi junctions (Connaught Place, ITO, AIIMS, Chandrawal WTP, Old Delhi, Laxmi Nagar, Mayur Vihar, Nehru Place, Okhla, Hauz Khas).
2. **Autonomous Fault Detection (`city_autopilot/ai_engine.py`)**:
   - Monitors 30 live sensors (15 BSES/IPGCL power feeders, 15 DJB water mains) using EWMA + Z-score anomaly scoring and multi-channel physical correlation (voltage/current/arc-dB for power; pressure/flow/acoustic-dB for water).
3. **Multi-Factor Severity Triage**:
   - Ranks active emergencies 0–100 across **Life Safety**, **Critical Infrastructure** (AIIMS Trauma Center, IP Estate Power Grid, Chandrawal & Okhla Water Works, Barakhamba Fire HQ, IIT Delhi), **Population Impact**, and **Cascade & Escalation Risk**.
4. **Nearest Repair Truck A* Dispatch**:
   - Computes shortest street-grid paths using A* across Delhi arterials and automatically dispatches the nearest compatible repair unit (`BSES-01/02`, `DJB-01/02`, `RAPID-01/02`), with critical pre-emption for life-safety emergencies.
5. **Smart AI Watchdog (`city_autopilot/watchdog.py`)**:
   - **Sensor Integrity Guard**: Cross-validates anomalies against multi-channel physics and neighbor grid nodes to block & quarantine single-channel sensor glitches before wasting a truck.
   - **Truck Stall & Failover Guard**: Detects stalled en-route repair units and automatically re-dispatches the next nearest healthy unit.
   - **Autopilot Heartbeat Supervision**: Detects inference loop freezes and self-heals automatically.
   - **SLA Starvation Guard**: Boosts priority of long-waiting unassigned incidents.
5. **100% Offline Operation (`city_autopilot/storage.py`, `static/sw.js`)**:
   - Zero external CDNs, APIs, or third-party packages. Persists all incidents and decisions locally in `city_autopilot_offline.db` (SQLite) and caches the UI shell via Service Worker.

## Running Locally

```powershell
python server.py --host 127.0.0.1 --port 8765
```

Then open `http://127.0.0.1:8765` in any browser.

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
