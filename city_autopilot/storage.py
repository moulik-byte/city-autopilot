"""Offline SQLite black-box recorder for incidents, AI decisions, and Watchdog audits."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional


class OfflineBlackBox:
    """Thread-safe local SQLite storage with zero external dependencies."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        if db_path is None:
            db_path = Path(__file__).resolve().parent.parent / "city_autopilot_offline.db"
        self.db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts REAL NOT NULL,
                        tick INTEGER NOT NULL,
                        source TEXT NOT NULL,
                        level TEXT NOT NULL,
                        message TEXT NOT NULL,
                        meta_json TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS incident_history (
                        incident_id TEXT PRIMARY KEY,
                        domain TEXT NOT NULL,
                        fault_type TEXT NOT NULL,
                        asset_name TEXT NOT NULL,
                        severity_score REAL NOT NULL,
                        severity_tier TEXT NOT NULL,
                        assigned_truck TEXT,
                        status TEXT NOT NULL,
                        detected_ts REAL NOT NULL,
                        resolved_ts REAL
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def record_event(
        self,
        ts: float,
        tick: int,
        source: str,
        level: str,
        message: str,
        meta: Optional[Dict[str, object]] = None,
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO events (ts, tick, source, level, message, meta_json) VALUES (?, ?, ?, ?, ?, ?)",
                    (ts, tick, source, level, message, json.dumps(meta or {})),
                )
                conn.commit()
            finally:
                conn.close()

    def upsert_incident(
        self,
        incident_id: str,
        domain: str,
        fault_type: str,
        asset_name: str,
        severity_score: float,
        severity_tier: str,
        assigned_truck: Optional[str],
        status: str,
        detected_ts: float,
        resolved_ts: Optional[float] = None,
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO incident_history (
                        incident_id, domain, fault_type, asset_name,
                        severity_score, severity_tier, assigned_truck,
                        status, detected_ts, resolved_ts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(incident_id) DO UPDATE SET
                        severity_score=excluded.severity_score,
                        severity_tier=excluded.severity_tier,
                        assigned_truck=excluded.assigned_truck,
                        status=excluded.status,
                        resolved_ts=excluded.resolved_ts
                    """,
                    (
                        incident_id,
                        domain,
                        fault_type,
                        asset_name,
                        severity_score,
                        severity_tier,
                        assigned_truck,
                        status,
                        detected_ts,
                        resolved_ts,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_recent_history(self, limit: int = 40) -> Dict[str, object]:
        with self._lock:
            conn = self._connect()
            try:
                events = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT id, ts, tick, source, level, message, meta_json FROM events ORDER BY id DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                ]
                incidents = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT * FROM incident_history ORDER BY detected_ts DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                ]
                counts = conn.execute("SELECT COUNT(*) AS total FROM events").fetchone()["total"]
                inc_counts = conn.execute("SELECT COUNT(*) AS total FROM incident_history").fetchone()["total"]
                return {
                    "db_path": str(self.db_path),
                    "total_events": counts,
                    "total_incidents": inc_counts,
                    "events": events,
                    "incidents": incidents,
                }
            finally:
                conn.close()
