"""
PhysicalTelemetryManager: Multi-Source Fusion, Clock Sync, Distance-Domain Alignment,
Watchdog Supervision, Isolated Sandbox Control, and Localhost IPC Command Router.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

from .brand_plugins import list_brand_plugins, parse_telematics_payload
from .discovery_ota import AutoDiscoveryService, OtaConfigStore
from .edge_math import EdgeFilterAndMath, RuleAnomalyEngine, VehicleStateMachine
from .fueltech_collector import CalibrationCurve, FuelTechCollector
from .mock_sandbox import SandboxMockEngine
from .obd_can_collector import ObdCanCollector
from .physical_lap_recorder import PhysicalLapRecorder
from .universal_importers import parse_universal_log_to_lap
from .schema import (
    AlertEvent,
    EnvironmentMode,
    HealthMetrics,
    SourceType,
    TelemetryFrame,
    VehicleProfile,
)
from .storage_security import EncryptedSessionBuffer
from .vbox_collector import VboxCollector


class PhysicalTelemetryManager:
    """
    Central coordinator for all physical & sandbox telemetry pipelines.
    Strictly separates `production` and `sandbox_test` environments.
    """

    def __init__(self, broadcast_cb: Callable[[Dict[str, Any]], Awaitable[None]]) -> None:
        self._broadcast = broadcast_cb
        self.environment: EnvironmentMode = EnvironmentMode.PRODUCTION
        self.vehicle_profile: VehicleProfile = VehicleProfile.CAR
        self.session_id: str = f"phys-{uuid.uuid4().hex[:10]}"

        self.discovery = AutoDiscoveryService()
        self.ota = OtaConfigStore()
        self.edge = EdgeFilterAndMath()
        self.state_machine = VehicleStateMachine()
        self.rules = RuleAnomalyEngine()

        self.obd = ObdCanCollector()
        self.fueltech = FuelTechCollector()
        self.vbox = VboxCollector()
        self.sandbox = SandboxMockEngine()
        self.lap_recorder = PhysicalLapRecorder()

        self.prod_buffer = EncryptedSessionBuffer(EnvironmentMode.PRODUCTION)
        self.sandbox_buffer = EncryptedSessionBuffer(EnvironmentMode.SANDBOX_TEST)

        self.health = HealthMetrics()
        self.recent_alerts: List[Dict[str, Any]] = []
        self.last_frame: Optional[TelemetryFrame] = None
        self._loop_task: Optional[asyncio.Task[None]] = None
        self._pending_batch: List[Dict[str, Any]] = []
        self._frame_counter: int = 0
        self._hz_window_start: float = time.monotonic()

    def start(self) -> None:
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._watchdog_loop())

    async def _watchdog_loop(self) -> None:
        """Supervises the telemetry acquisition loop and restarts automatically on unexpected errors."""
        while True:
            try:
                await self._run_loop()
            except asyncio.CancelledError:
                break
            except Exception:
                self.health.watchdog_restarts += 1
                self.health.error_count += 1
                await asyncio.sleep(1.0)

    async def _run_loop(self) -> None:
        last_ts = time.monotonic()
        while True:
            hz = self.sandbox.cfg.hz if self.sandbox.running else 10.0
            sleep_s = 1.0 / max(2.0, min(60.0, hz))
            await asyncio.sleep(sleep_s)

            now = time.monotonic()
            dt = now - last_ts
            last_ts = now

            if self.sandbox.running and not self.sandbox.paused:
                per_source = self.sandbox.step(dt)
                if per_source:
                    await self._fuse_and_emit(
                        per_source=per_source,
                        env=EnvironmentMode.SANDBOX_TEST,
                        is_simulated=True,
                        lap_distance_m=self.sandbox.lap_distance_m,
                        profile=self.sandbox.cfg.vehicle_profile,
                    )

    async def _fuse_and_emit(
        self,
        per_source: Dict[str, Dict[str, float]],
        env: EnvironmentMode,
        is_simulated: bool,
        lap_distance_m: float,
        profile: VehicleProfile,
    ) -> None:
        t0 = time.monotonic()
        merged: Dict[str, float] = {}
        channel_sources: Dict[str, str] = {}

        # Priority order for multi-source fusion: FuelTech -> VBOX -> OBD/CAN -> Sim Ref
        for src in ("obd_can", "vbox", "fueltech", "sim_console"):
            if src in per_source:
                for k, v in per_source[src].items():
                    merged[k] = v
                    channel_sources[k] = src

        cleaned = self.edge.filter_channels(merged)
        math_ch = self.edge.compute_math_channels(cleaned, profile=profile)
        cleaned.update(math_ch)
        for mk in math_ch:
            channel_sources[mk] = "math_edge"

        if "gnss_lat" in cleaned and "gnss_lon" in cleaned:
            self.vbox.update_gnss(
                float(cleaned["gnss_lat"]),
                float(cleaned["gnss_lon"]),
                lap_length_hint_m=lap_distance_m if lap_distance_m > 300.0 else None,
            )

        v_state = self.state_machine.evaluate(cleaned)
        primary_src = (
            SourceType.FUELTECH
            if "fueltech" in per_source
            else SourceType.VBOX
            if "vbox" in per_source
            else SourceType.OBD
        )

        frame = TelemetryFrame(
            timestamp_utc=datetime.now(timezone.utc).isoformat(),
            monotonic_s=t0,
            lap_distance_m=lap_distance_m,
            environment=env,
            is_simulated=is_simulated,
            source_type=primary_src,
            vehicle_profile=profile,
            session_id=self.session_id,
            channels=cleaned,
            channel_sources=channel_sources,
            vehicle_state=v_state,
            metadata={
                "detected_track": self.vbox.detected_track,
                "detected_track_id": self.vbox.detected_track_id,
                "active_sources": list(per_source.keys()),
                "lap_number": self.sandbox.lap_number if is_simulated else self.vbox.current_lap,
            },
        )
        self.last_frame = frame
        self.lap_recorder.append(frame)

        # Evaluate critical mechanical/safety rules
        alerts: List[AlertEvent] = self.rules.evaluate(cleaned, source=primary_src.value)
        for al in alerts:
            self.recent_alerts.insert(0, al.to_dict())
        self.recent_alerts = self.recent_alerts[:30]

        # Batch & encrypted buffer stats
        self._pending_batch.append(frame.to_dict())
        buf = self.sandbox_buffer if env == EnvironmentMode.SANDBOX_TEST else self.prod_buffer
        if len(self._pending_batch) >= 40:
            buf.enqueue_encrypted(self._pending_batch)
            self._pending_batch.clear()

        # Update real Hz & health metrics
        self._frame_counter += 1
        elapsed = time.monotonic() - self._hz_window_start
        if elapsed >= 1.0:
            self.health.actual_hz = round(self._frame_counter / elapsed, 1)
            self._frame_counter = 0
            self._hz_window_start = time.monotonic()
        q_batches, q_bytes = buf.stats()
        self.health.buffer_queued_frames = q_batches
        self.health.buffer_bytes = q_bytes
        self.health.active_sources = list(per_source.keys())
        self.health.send_latency_ms = round((time.monotonic() - t0) * 1000.0, 2)

        await self._broadcast(
            {
                "type": "phys_telemetry",
                "frame": frame.to_dict(),
                "alerts": [a.to_dict() for a in alerts],
                "health": self.health.to_dict(),
            }
        )

    def get_full_status(self) -> Dict[str, Any]:
        return {
            "type": "phys_status",
            "environment": self.environment.value,
            "vehicle_profile": self.vehicle_profile.value,
            "session_id": self.session_id,
            "discovered_devices": [d.to_dict() for d in self.discovery.scan_all()],
            "brand_plugins": list_brand_plugins(),
            "ota_configs": self.ota.list_configs(),
            "fueltech": self.fueltech.get_status(),
            "vbox": self.vbox.get_status(),
            "obd_can": self.obd.get_status(),
            "sandbox": self.sandbox.get_status(),
            "health": self.health.to_dict(),
            "recent_alerts": self.recent_alerts[:15],
        }

    async def handle_ipc_command(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        """Handles authenticated localhost WebSocket commands prefixed with `phys_`."""
        cmd = str(msg.get("type", ""))
        if cmd == "phys_get_status":
            return self.get_full_status()

        if cmd == "phys_set_profile":
            prof = str(msg.get("profile", "car"))
            if prof in ("car", "motorcycle", "truck"):
                self.vehicle_profile = VehicleProfile(prof)
                self.sandbox.cfg.vehicle_profile = self.vehicle_profile
            return self.get_full_status()

        if cmd == "phys_sandbox_control":
            action = str(msg.get("action", ""))
            if action == "start":
                self.environment = EnvironmentMode.SANDBOX_TEST
                mocks = msg.get("mocks")
                if isinstance(mocks, list):
                    self.sandbox.cfg.active_mocks = {str(m) for m in mocks}
                if not self.sandbox.cfg.active_mocks:
                    self.sandbox.cfg.active_mocks = {"fueltech", "vbox", "obd_can"}
                if "hz" in msg:
                    self.sandbox.cfg.hz = float(msg["hz"])
                if "speed_multiplier" in msg:
                    self.sandbox.cfg.speed_multiplier = float(msg["speed_multiplier"])
                if "scenario" in msg:
                    self.sandbox.cfg.scenario = str(msg["scenario"])
                self.sandbox.running = True
                self.sandbox.paused = False
            elif action == "pause":
                self.sandbox.paused = not self.sandbox.paused
            elif action == "stop":
                self.sandbox.running = False
                self.sandbox.paused = False
                self.environment = EnvironmentMode.PRODUCTION
            elif action == "toggle_anomaly":
                anom = str(msg.get("anomaly", ""))
                if anom in self.sandbox.cfg.inject_anomalies:
                    self.sandbox.cfg.inject_anomalies.remove(anom)
                elif anom:
                    self.sandbox.cfg.inject_anomalies.add(anom)
            return self.get_full_status()

        if cmd == "phys_load_dbc":
            name = str(msg.get("name", "custom.dbc"))
            content = str(msg.get("content", ""))
            sig_count = self.obd.load_dbc(name, content)
            return {"type": "phys_ack", "cmd": cmd, "ok": True, "signals_loaded": sig_count}

        if cmd == "phys_set_calibration":
            curve = CalibrationCurve(
                channel=str(msg.get("channel", "oil_pressure_bar")),
                kind=str(msg.get("kind", "linear")),
                scale=float(msg.get("scale", 1.0)),
                offset=float(msg.get("offset", 0.0)),
            )
            self.fueltech.set_calibration(curve)
            return {"type": "phys_ack", "cmd": cmd, "ok": True, "calibrations": len(self.fueltech.calibrations)}

        if cmd == "phys_read_dtcs":
            if self.sandbox.running:
                self.obd.dtc_codes = [
                    {"code": "P0300", "status": "pending", "desc": "Random/Multiple Cylinder Misfire (Sandbox)"},
                    {"code": "P0171", "status": "active", "desc": "System Too Lean Bank 1 (Sandbox)"},
                ]
            return {"type": "phys_dtcs", "dtcs": self.obd.dtc_codes}

        if cmd == "phys_clear_dtcs":
            self.obd.dtc_codes = []
            return {"type": "phys_dtcs", "dtcs": []}

        if cmd == "phys_export_lap":
            lap = self.lap_recorder.export_lap(car_name=str(msg.get("car_name", "Veículo Físico")))
            return {"type": "phys_lap_exported", "lap": lap}

        if cmd == "phys_import_log":
            lap = parse_universal_log_to_lap(
                filename=str(msg.get("filename", "log.vbo")),
                content=str(msg.get("content", "")),
                source_format=str(msg.get("format", "auto")),
                track_name=str(msg.get("track_name", "Pista Real")),
                car_name=str(msg.get("car_name", "Veículo Físico")),
            )
            return {"type": "phys_lap_imported", "lap": lap}

        if cmd == "phys_parse_telematics":
            vendor = str(msg.get("vendor", "teltonika"))
            raw_payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else {}
            parsed = parse_telematics_payload(vendor, raw_payload)
            return {"type": "phys_telematics_parsed", "vendor": vendor, "channels": parsed}

        return {"type": "phys_ack", "cmd": cmd, "ok": False, "error": "Unknown physical telemetry command"}
