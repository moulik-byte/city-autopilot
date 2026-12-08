"""Zero-dependency offline HTTP + SSE Control Room Server for City Maintenance AI Autopilot."""

from __future__ import annotations

import argparse
import json
import mimetypes
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from city_autopilot.simulation import CitySimulation

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ControlRoomApp:
    def __init__(self, sim: Optional[CitySimulation] = None) -> None:
        self.sim = sim or CitySimulation()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start_loop(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop_loop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.sim.step()
            except Exception as exc:  # pragma: no cover
                print(f"[Simulation Loop Error] {exc}")
            time.sleep(0.28)


def make_handler(app: ControlRoomApp):
    class RequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:
            # Keep terminal output clean during SSE streaming
            return

        def _send_json(self, payload: object, status: int = 200) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, file_path: Path) -> None:
            if not file_path.exists() or not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            if file_path.suffix == ".js":
                mime = "application/javascript"
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/state":
                self._send_json(app.sim.get_snapshot())
                return

            if path == "/api/history":
                self._send_json(app.sim.blackbox.get_recent_history(limit=50))
                return

            if path == "/api/health":
                snap = app.sim.get_snapshot()
                self._send_json({"ok": True, "offline": True, "tick": snap["meta"]["tick"], "watchdog": snap["watchdog"]})
                return

            if path == "/api/stream":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                try:
                    while not app._stop_event.is_set():
                        data = json.dumps(app.sim.get_snapshot())
                        chunk = f"data: {data}\n\n".encode("utf-8")
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        time.sleep(0.25)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return
                return

            if path == "/":
                self._send_file(STATIC_DIR / "index.html")
                return

            safe_rel = path.lstrip("/")
            target = (STATIC_DIR / safe_rel).resolve()
            if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            self._send_file(target)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/control":
                self.send_error(HTTPStatus.NOT_FOUND)
                return

            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json({"ok": False, "error": "Invalid JSON"}, status=400)
                return

            action = body.get("action")
            sim = app.sim
            result: dict = {"ok": True, "action": action}

            if action == "toggle_autopilot":
                sim.autopilot_enabled = not sim.autopilot_enabled
                sim._log(
                    "SYSTEM",
                    "INFO",
                    f"AI Autopilot switched {'ON (Autonomous)' if sim.autopilot_enabled else 'OFF (Manual Advisory)'}.",
                )
            elif action == "toggle_pause":
                sim.paused = not sim.paused
            elif action == "toggle_ambient":
                sim.auto_ambient_faults = not sim.auto_ambient_faults
            elif action == "set_speed":
                spd = float(body.get("speed", 1.0))
                sim.speed_multiplier = max(0.5, min(4.0, spd))
            elif action == "inject_power":
                result["asset_id"] = sim.inject_fault(domain="POWER", asset_id=body.get("asset_id"))
            elif action == "inject_water":
                result["asset_id"] = sim.inject_fault(domain="WATER", asset_id=body.get("asset_id"))
            elif action == "trigger_storm":
                result["assets"] = sim.trigger_storm()
            elif action == "chaos_sensor_glitch":
                result["sensor_id"] = sim.inject_sensor_glitch()
            elif action == "chaos_truck_stall":
                result["truck_id"] = sim.inject_truck_stall()
                if result["truck_id"] is None:
                    result["note"] = "No en-route truck available to stall right now."
            elif action == "chaos_autopilot_freeze":
                sim.inject_autopilot_freeze()
            elif action == "manual_dispatch":
                inc_id = body.get("incident_id")
                trk_id = body.get("truck_id")
                result["dispatched"] = sim.manual_dispatch(inc_id, trk_id)
            elif action == "reset":
                sim.reset(seed_initial_demo=True)
            else:
                self._send_json({"ok": False, "error": f"Unknown action: {action}"}, status=400)
                return

            result["snapshot"] = sim.get_snapshot()
            self._send_json(result)

    return RequestHandler


def main() -> None:
    parser = argparse.ArgumentParser(description="Offline City Maintenance AI Autopilot Control Room")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    app = ControlRoomApp()
    app.start_loop()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(app))
    print(f"City Maintenance AI Autopilot running offline at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop_loop()
        server.server_close()


if __name__ == "__main__":
    main()
