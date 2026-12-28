"""
Lap Recorder for ACC Telemetry.
Records 60Hz telemetry points when AC_LIVE (status == 2) and not in pit (isInPit == 0).
Detects lap completion, computes exact S1/S2/S3 sector times, ignores incomplete out-laps,
saves laps to /collector/laps/ACC_{track}_{car}_{lapTime}.json, and returns completed lap payloads.
"""

import json
import math
import os
import subprocess
import sys
import time
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from acc_reader import ACCSnapshot
from hd_recorder import HdLapRecorder
from incident_detector import IncidentDetector
from input_device_detector import DetectedInputDevice, LapInputDeviceTracker
from lap_validity import LapValidityTracker
from tournament_collision import (
    TournamentCollisionConfig,
    TournamentCollisionDetector,
    normalize_acc_snapshot,
)
from tournament_dispatcher import TournamentEventDispatcher


def _clean_str(val: str) -> str:
    return val.split("\x00", 1)[0].strip()


def _sanitize_filename(val: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", val).strip("_") or "unknown"


def _format_lap_time_filename(ms: int) -> str:
    if ms <= 0:
        return "0_00_000"
    minutes = ms // 60000
    seconds = (ms % 60000) // 1000
    millis = ms % 1000
    return f"{minutes}_{seconds:02d}_{millis:03d}"


def convert_acc_gear(raw_gear: int) -> int:
    """
    ACC raw gear: 0 = Reverse, 1 = Neutral, 2 = 1st, 3 = 2nd, ...
    Converted gear: -1 = Reverse, 0 = Neutral, 1 = 1st, 2 = 2nd, ...
    """
    return raw_gear - 1


AC_SESSION_TYPE_MAP: Dict[int, str] = {
    0: "Treino",
    1: "Classificação",
    2: "Corrida",
    3: "Hotlap",
    4: "Time Attack",
    5: "Drift",
    6: "Drag",
    7: "Hotstint",
    8: "Superpole de Hotlap",
    9: "Carreira",
    10: "Carreira - Licença",
    11: "Carreira - Campeonato",
    12: "Carreira - Desafio",
    13: "Endurance",
    14: "Track Day",
    15: "Evento Especial",
    16: "Multiplayer",
    17: "Ghost Replay",
}


def map_session_type(raw_session: int) -> str:
    return AC_SESSION_TYPE_MAP.get(int(raw_session), "")


MIN_VALID_LAP_MS = 15_000
MIN_MOVING_SAMPLES = 50


class LapRecorder:
    def __init__(self, laps_dir: Optional[Path] = None) -> None:
        self.laps_dir = laps_dir or (Path(__file__).resolve().parent / "laps")
        self.laps_dir.mkdir(parents=True, exist_ok=True)

        self._points: List[Dict[str, Any]] = []
        self._last_completed_laps: Optional[int] = None
        self._last_norm_pos: Optional[float] = None
        self._last_sector_index: int = 0
        self._sector_times_ms: List[int] = [0, 0, 0]
        self._lap_started_cleanly: bool = False
        self._lap_is_valid: bool = True
        self._lap_air_temp: float = 0.0
        self._lap_road_temp: float = 0.0
        self._lap_tyre_compound: str = ""
        self._last_saved_lap_num: int = -1  # guard against double-save
        self._fuel_at_lap_start: float = 0.0  # litres at start of this lap
        self._invalid_point: Optional[Dict[str, float]] = None
        self._cached_game: str = "ACC"
        self._last_game_check: float = 0.0
        self._lap_cross_cooldown: int = 0  # ticks to ignore secondary lap-cross signal (e.g. iRacing LapCompleted vs LapDistPct 1-tick desync)
        # Pit stop & maintenance duration tracking (all simulators)
        self._pit_lane_enter_ts: Optional[float] = None
        self._pit_service_start_ts: Optional[float] = None
        self._pit_service_accum_ms: int = 0
        self._pit_box_point: Optional[Dict[str, float]] = None
        self._pending_pit_stop: Optional[Dict[str, Any]] = None
        self._hd_recorder = HdLapRecorder(target_hz=100)
        self._incident_detector = IncidentDetector()
        self._validity_tracker = LapValidityTracker()
        # Universal Tournament Collision & Clean-Race Scoring Engine (desacoplado, non-blocking)
        t_cfg = TournamentCollisionConfig.from_env()
        if not t_cfg.spool_file:
            local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            t_cfg.spool_file = os.path.join(local_app, "BESTLAPS", "tournament_events_spool.jsonl")
        self._tournament_detector = TournamentCollisionDetector(t_cfg)
        self._tournament_dispatcher = TournamentEventDispatcher(t_cfg, auto_start=t_cfg.enabled)
        self._tournament_session_id: str = f"sess_{int(time.time())}"
        self._last_recorded_frame_sig: Optional[tuple] = None
        # Real-time hardware input activity counters (reset every lap)
        self._hw_kb_hits: int = 0
        self._hw_pad_hits: int = 0
        self._hw_wheel_hits: int = 0
        self._active_realtime_device: Optional[str] = None
        self._last_xinput_packets: Dict[int, int] = {}
        self._last_wheel_axes: Dict[int, tuple] = {}
        self._last_hw_poll_ts: float = 0.0
        self._input_tracker = LapInputDeviceTracker()
        self._last_ilast_time: Optional[int] = None
        # Rally point-to-point stage tracking (AC Rally has no S/F line and completedLaps never increments)
        self._rally_done: bool = False
        self._rally_max_norm: float = 0.0
        self._rally_frozen_ticks: int = 0
        self._rally_last_ms: int = 0
        self._rally_start_ts: Optional[float] = None
        self._rally_path_m: float = 0.0
        self._rally_last_snap: Optional[ACCSnapshot] = None
        self._rally_active: bool = False

    def _detect_active_game(self, sm_version: str = "", ac_version: str = "") -> str:
        clean_ver = (sm_version or "").split("\x00", 1)[0].strip()
        clean_ac  = (ac_version or "").split("\x00", 1)[0].strip()
        if clean_ac == "BESTLAPS_EVO" or clean_ver == "BESTLAPS Evo":
            return "BESTLAPS Evo"
        if clean_ver in (
            "GT7", "Forza", "FH4", "FH5", "FH6", "FH5/6",
            "F1", "F1 23", "F1 24", "F1 25", "F1 26",
            "RaceRoom", "iRacing", "LMU", "AMS2",
            "DiRT Rally", "DiRT Rally 2.0",
            "AC EVO", "AC Rally",
            "EA SPORTS WRC", "BeamNG.drive", "rFactor 2", "KartKraft", "RBR",
            "BESTLAPS Evo", "BESTLAPS Sim 3D",
        ):
            return clean_ver

        # If we reached here, the snapshot came from Local\acpmf_physics (BESTLAPS Evo / Assetto Corsa / ACC).
        # Use ultra-fast in-process Win32 Toolhelp32 snapshot (0.3ms, ZERO tasklist.exe child processes!) cached for 5s.
        now = time.time()
        if now - self._last_game_check < 5.0:
            return self._cached_game
        self._last_game_check = now
        try:
            import ctypes
            from ctypes import wintypes

            class _PE32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32W)]
            k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32W)]
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            h_snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
            detected = ""
            if h_snap and h_snap != wintypes.HANDLE(-1).value:
                try:
                    pe = _PE32W()
                    pe.dwSize = ctypes.sizeof(_PE32W)
                    if k32.Process32FirstW(h_snap, ctypes.byref(pe)):
                        while True:
                            exe = pe.szExeFile.lower()
                            if exe in ("bestlapsevo-win64-shipping.exe", "bestlapsevo.exe"):
                                detected = "BESTLAPS Evo"
                                break
                            if exe in ("assettocorsaevo.exe", "acevo.exe"):
                                detected = "AC EVO"
                                break
                            if exe in ("assettocorsarally.exe", "acrally.exe", "acr.exe", "acr-win64-shipping.exe", "assettocorsarally-win64-shipping.exe"):
                                detected = "AC Rally"
                                break
                            if exe == "ac2-win64-shipping.exe":
                                detected = "ACC"
                            elif exe in ("acs.exe", "acs_x86.exe") and not detected:
                                detected = "AC"
                            if not k32.Process32NextW(h_snap, ctypes.byref(pe)):
                                break
                finally:
                    k32.CloseHandle(h_snap)
            self._cached_game = detected or "ACC"
        except Exception:
            self._cached_game = "ACC"
        return self._cached_game

    def reset_current_lap(self) -> None:
        self._points = []
        self._sector_times_ms = [0, 0, 0]
        self._lap_is_valid = True
        self._invalid_point = None
        self._last_recorded_frame_sig = None
        self._hw_kb_hits = 0
        self._hw_pad_hits = 0
        self._hw_wheel_hits = 0
        self._active_realtime_device = None
        self._hd_recorder.reset()
        self._incident_detector.reset_lap()
        self._validity_tracker.reset_lap()
        self._rally_max_norm = 0.0
        self._rally_frozen_ticks = 0
        self._rally_start_ts = None
        self._rally_path_m = 0.0

    def flush_pending(self) -> Optional[Dict[str, Any]]:
        """Save an in-progress rally stage when the game leaves the stage (menu, results, exit, no data)."""
        if not self._rally_active or self._rally_done or self._rally_last_snap is None:
            return None
        pts = self._points
        snap = self._rally_last_snap
        self._rally_active = False
        last_ms = int(pts[-1]["timeMs"]) if pts else 0
        track_len = float(snap.static.trackSPlineLength or 0.0)
        enough = len(pts) >= 30 and last_ms >= 10000 and (
            self._rally_max_norm >= 0.50 or self._rally_path_m >= 1000.0
        )
        print(
            f"[STAGE FLUSH] pts={len(pts)} time={last_ms}ms maxNorm={self._rally_max_norm:.3f} "
            f"path={self._rally_path_m:.0f}m len={track_len:.0f}m save={enough}"
        )
        saved: Optional[Dict[str, Any]] = None
        if enough:
            full = self._rally_max_norm >= 0.90 or (track_len > 100 and self._rally_path_m >= 0.9 * track_len)
            if not full:
                self._lap_is_valid = False
            saved = self._build_and_save_lap(snap, force_time_ms=last_ms)
        self.reset_current_lap()
        self._rally_done = False
        return saved

    def _rally_stage_step(self, snap: ACCSnapshot, norm_pos: float, cur_ms: int, x: float, z: float) -> Optional[Dict[str, Any]]:
        """Point-to-point stage recorder: saves the WHOLE stage run as one lap (finish, restart or abort)."""
        g = snap.graphics
        p = snap.physics
        speed = float(p.speedKmh)
        self._rally_last_snap = snap
        self._rally_active = True
        track_len = float(snap.static.trackSPlineLength or 0.0)

        if self._rally_done:
            # Waiting for the next stage start (clock reset or car back at the start line)
            if norm_pos < 0.05 or cur_ms + 3000 < self._rally_last_ms:
                self._rally_done = False
                self.reset_current_lap()
            self._rally_last_ms = cur_ms
            return None

        pts = self._points
        if not pts:
            self._rally_last_ms = cur_ms
            return None

        self._rally_max_norm = max(self._rally_max_norm, norm_pos)
        seg = math.hypot(x - float(pts[-1]["x"]), z - float(pts[-1]["z"]))
        if seg < 100.0:
            self._rally_path_m += seg
        last_pt_ms = int(pts[-1]["timeMs"])
        if cur_ms == self._rally_last_ms and speed < 8.0:
            self._rally_frozen_ticks += 1
        else:
            self._rally_frozen_ticks = 0
        self._rally_last_ms = cur_ms

        clock_reset = cur_ms + 3000 < last_pt_ms
        wrapped = (
            self._last_norm_pos is not None and self._last_norm_pos > 0.9 and norm_pos < 0.05
        )
        new_ilast = (
            self._last_ilast_time is not None
            and int(g.iLastTime) > 5000
            and int(g.iLastTime) != self._last_ilast_time
        )
        covered = self._rally_max_norm >= 0.90 or (track_len > 100.0 and self._rally_path_m >= 0.9 * track_len)
        finished = covered and (
            speed < 8.0 or self._rally_frozen_ticks > 60 or clock_reset or wrapped or new_ilast
        )
        aborted = (clock_reset or wrapped) and (self._rally_max_norm >= 0.50 or self._rally_path_m >= 1000.0) and not finished

        if not (finished or aborted):
            return None

        saved: Optional[Dict[str, Any]] = None
        if len(pts) >= 30 and last_pt_ms > 5000:
            if not finished:
                self._lap_is_valid = False
            elapsed_ms = last_pt_ms
            if new_ilast and 5000 < int(g.iLastTime) < 3_600_000 and abs(int(g.iLastTime) - last_pt_ms) < 4000:
                elapsed_ms = int(g.iLastTime)
            saved = self._build_and_save_lap(snap, force_time_ms=elapsed_ms)
        else:
            print(f"[STAGE SKIPPED] pts={len(pts)} time={last_pt_ms}ms")

        self.reset_current_lap()
        self._lap_started_cleanly = True
        self._lap_air_temp = float(p.airTemp)
        self._lap_road_temp = float(p.roadTemp)
        self._lap_tyre_compound = _clean_str(g.tyreCompound) or "dry_compound"
        self._fuel_at_lap_start = round(float(p.fuel), 3)
        # After a real finish wait for the next start; after restart/abort keep recording the new run
        self._rally_done = bool(finished and not (clock_reset or wrapped))
        return saved

    def process_snapshot(self, snap: ACCSnapshot) -> Dict[str, Any]:
        """
        Processes a 60Hz ACC snapshot.
        Returns a dict with:
          - live_telemetry: dict for real-time HUD streaming
          - completed_lap: optional full lap dict if a lap just finished
        """
        g = snap.graphics
        p = snap.physics
        s = snap.static

        status = g.status  # 0=OFF, 1=REPLAY, 2=LIVE, 3=PAUSE
        is_in_pit = g.isInPit == 1
        norm_pos = max(0.0, min(1.0, float(g.normalizedCarPosition)))
        track_length = float(s.trackSPlineLength) if s.trackSPlineLength > 10.0 else 5000.0
        lap_distance = norm_pos * track_length

        # Extract player 3D coordinates (X, Y, Z) using playerCarID
        car_idx = g.playerCarID if 0 <= g.playerCarID < 60 else 0
        coord_x = float(g.carCoordinates[car_idx][0])
        coord_y = float(g.carCoordinates[car_idx][1])
        coord_z = float(g.carCoordinates[car_idx][2])

        # Proteção contra frames inválidos/zerados (0,0,0) ou NaN momentâneo na memória do simulador:
        # ignora apenas a coordenada corrompida sem interromper nem resetar a gravação da volta.
        coord_invalid = (
            not math.isfinite(coord_x)
            or not math.isfinite(coord_y)
            or not math.isfinite(coord_z)
            or (abs(coord_x) < 1e-6 and abs(coord_y) < 1e-6 and abs(coord_z) < 1e-6)
        )
        if coord_invalid and self._points:
            coord_x = float(self._points[-1]["x"])
            coord_y = float(self._points[-1].get("y", 0.0))
            coord_z = float(self._points[-1]["z"])

        # Auto-Steward 60Hz incident & cleanliness tracking
        if status == 2 and not is_in_pit:
            try:
                dmg_arr = getattr(p, "carDamage", None)
                dmg_total = sum(float(dmg_arr[i]) for i in range(5)) if dmg_arr is not None else None
            except Exception:
                dmg_total = None
            try:
                g_lat = float(p.accG[0])
                g_lon = float(p.accG[2])
            except Exception:
                g_lat, g_lon = 0.0, 0.0
            self._incident_detector.update(
                {
                    "splinePos": norm_pos,
                    "speedKmh": float(p.speedKmh),
                    "gLat": g_lat,
                    "gLon": g_lon,
                    "isValidLap": bool(g.isValidLap),
                    "carDamageTotal": dmg_total,
                    "nativeIncidentCount": getattr(snap, "native_incident_count", None),
                }
            )
            # Rastreamento universal de validade da volta (persiste invalidação até o fim da volta N)
            try:
                self._validity_tracker.update(
                    lap_num=int(g.completedLaps),
                    sim_is_valid_lap=bool(g.isValidLap),
                    sim_time_ms=int(g.iCurrentTime),
                    lap_dist_pct=float(norm_pos),
                    tyres_out=int(getattr(p, "numberOfTyresOut", 0) or 0),
                    source_hint=self._cached_game,
                )
            except Exception:
                pass
            try:
                t_snap = normalize_acc_snapshot(
                    snap,
                    sim_name=self._cached_game,
                    session_id=self._tournament_session_id,
                )
                collision_ev = self._tournament_detector.update(t_snap)
                if collision_ev is not None:
                    self._tournament_dispatcher.enqueue(collision_ev)
            except Exception:
                pass

        gear = convert_acc_gear(int(p.gear))
        steer_deg = float(p.steerAngle) * (180.0 / math.pi)
        # ACC steerAngle is normalized or radians depending on car; if within [-1, 1] scale to ~450deg,
        # otherwise convert radians. In ACC shared memory steerAngle is normalized [-1, 1] representing lock.
        # Standard GT3 steering lock is ~480 deg (240 deg each side) or ~360-540 deg.
        if abs(p.steerAngle) <= 1.05:
            steer_deg = float(p.steerAngle) * 270.0

        # Tyre pressures FL/FR/RL/RR - ACC wheelPressure is in PSI
        tyre_pressure = [round(float(p.wheelPressure[i]), 2) for i in range(4)]
        # Tyre temperature: try every available field, use the first that has non-zero values.
        # In ACC: tyreCoreTemperature and tyreTemp tend to be populated; tyreTempI/M/O may be zero.
        def _best_tyre_temp() -> list:
            for field in ('tyreCoreTemperature', 'tyreTemp', 'tyreTempM', 'tyreTempI', 'tyreTempO'):
                vals = [round(float(getattr(p, field)[i]), 1) for i in range(4)]
                if any(v > 0 for v in vals):
                    return vals
            return [0.0, 0.0, 0.0, 0.0]
        tyre_temp = _best_tyre_temp()
        # Inner / Middle / Outer tyre temps (when populated by ACC)
        tyre_temp_imo = [
            [
                round(float(p.tyreTempI[i]), 1),
                round(float(p.tyreTempM[i]), 1),
                round(float(p.tyreTempO[i]), 1),
            ]
            for i in range(4)
        ]
        # Current fuel level (L)
        fuel_level = round(float(p.fuel), 3)

        live_point = {
            "dist": round(lap_distance, 4),
            "normPos": round(norm_pos, 7),
            "timeMs": int(g.iCurrentTime),
            "speed": round(float(p.speedKmh), 3),
            "gas": round(float(p.gas) * 100.0, 3),
            "brake": round(float(p.brake) * 100.0, 3),
            "steer": round(steer_deg, 3),
            "gear": gear,
            "rpm": int(p.rpms),
            "latG": round(float(p.accG[0]), 4),
            "longG": round(float(p.accG[2]), 4),
            "abs": 1 if (p.abs > 0.0 or p.absInAction > 0) else 0,
            "tc": 1 if (p.tc > 0.0 or p.tcinAction > 0) else 0,
            "x": round(coord_x, 4),
            "z": round(coord_z, 4),
            # --- new fields ---
            "tyrePressure": tyre_pressure,   # [FL, FR, RL, RR] PSI
            "tyreTemp": tyre_temp,           # [FL, FR, RL, RR] °C (surface avg)
            "tyreTempIMO": tyre_temp_imo,    # [[I,M,O], ...] °C per wheel
            "tyreWear": [round(float(p.tyreWear[i]), 3) for i in range(4)],
            "fuel": fuel_level,              # litres remaining
        }

        # Real GPS (WGS84) per telemetry point when the simulator provides it (iRacing). Lets the Studio draw the
        # driver's exact line on the real satellite map without any name lookup or alignment guess.
        try:
            gps_lat = float(getattr(g, "gpsLat", 0.0) or 0.0)
            gps_lon = float(getattr(g, "gpsLon", 0.0) or 0.0)
            if (abs(gps_lat) > 1e-6 or abs(gps_lon) > 1e-6) and abs(gps_lat) <= 90.0 and abs(gps_lon) <= 180.0:
                live_point["lat"] = round(gps_lat, 8)
                live_point["lon"] = round(gps_lon, 8)
                live_point["alt"] = round(float(getattr(g, "gpsAlt", 0.0) or 0.0), 3)
        except Exception:
            pass

        # --- MoTeC HD Engineering channels (Phase 1, 100% additive) ---
        try:
            susp = getattr(p, "suspensionTravel", None)
            if susp is not None and len(susp) >= 4:
                live_point["suspTravel"] = [round(float(susp[i]) * 1000.0, 2) for i in range(4)]
            rh = getattr(p, "rideHeight", None)
            if rh is not None and len(rh) >= 2:
                live_point["rideHeight"] = [round(float(rh[i]) * 1000.0, 2) for i in range(2)]
            pitch_val = getattr(p, "pitch", None)
            if pitch_val is not None:
                live_point["pitch"] = round(math.degrees(float(pitch_val)), 3)
            roll_val = getattr(p, "roll", None)
            if roll_val is not None:
                live_point["roll"] = round(math.degrees(float(roll_val)), 3)
            wslip = getattr(p, "wheelSlip", None)
            if wslip is not None and len(wslip) >= 4:
                live_point["wheelSlip"] = [round(float(wslip[i]), 3) for i in range(4)]
            btemp = getattr(p, "brakeTemp", None)
            if btemp is not None and len(btemp) >= 4:
                live_point["brakeTemp"] = [round(float(btemp[i]), 1) for i in range(4)]
            bbias = getattr(p, "brakeBias", None)
            if bbias is not None and float(bbias) > 0:
                live_point["brakeBias"] = round(float(bbias) * 100.0 if float(bbias) <= 1.0 else float(bbias), 2)
            wload = getattr(p, "wheelLoad", None)
            if wload is not None and len(wload) >= 4:
                live_point["suspLoad"] = [round(float(wload[i]), 1) for i in range(4)]
            wspd = getattr(p, "wheelAngularSpeed", None)
            if wspd is not None and len(wspd) >= 4:
                live_point["wheelSpeed"] = [round(abs(float(wspd[i])) * 0.33 * 3.6, 1) for i in range(4)]
            clutch_val = getattr(p, "clutch", None)
            if clutch_val is not None:
                live_point["clutch"] = round(float(clutch_val) * 100.0, 1)
            live_point["vertG"] = round(float(p.accG[1]), 3)
            wtemp = getattr(p, "waterTemp", None)
            if wtemp is not None and float(wtemp) > 0:
                live_point["waterTemp"] = round(float(wtemp), 1)
            turbo = getattr(p, "turboBoost", None)
            if turbo is not None:
                live_point["turboBoost"] = round(float(turbo), 3)
            live_point["pitLimiter"] = 1 if int(getattr(p, "pitLimiterOn", 0) or 0) > 0 else 0
            live_point["drs"] = 1 if int(getattr(p, "drs", 0) or 0) > 0 else 0
            ers = getattr(p, "kersCharge", None)
            if ers is not None:
                live_point["ers"] = round(float(ers) * 100.0, 1)
            tyres_out_n = int(getattr(p, "numberOfTyresOut", 0) or 0)
            if tyres_out_n > 0:
                live_point["tyresOut"] = min(4, tyres_out_n)
            # v2.25.0 Pro Channels (3-Layer Tire Core vs Surface, Yaw Rate, Marbles, FFB, Track Evolution, Pit & Stewardship)
            tcore = getattr(p, "tyreCoreTemperature", None)
            if tcore is not None and len(tcore) >= 4:
                live_point["tyreTempCore"] = [round(float(tcore[i]), 1) for i in range(4)]
            tsurf = getattr(p, "tyreTemp", None)
            if tsurf is not None and len(tsurf) >= 4 and max(float(tsurf[i]) for i in range(4)) > 1.0:
                live_point["tyreTempSurf"] = [round(float(tsurf[i]), 1) for i in range(4)]
            tdirty = getattr(p, "tyreDirtyLevel", None)
            if tdirty is not None and len(tdirty) >= 4:
                live_point["tyreDirty"] = [round(float(tdirty[i]), 3) for i in range(4)]
            ang_vel = getattr(p, "localAngularVel", None)
            if ang_vel is not None and len(ang_vel) >= 3:
                live_point["yawRateDegS"] = round(math.degrees(float(ang_vel[1])), 2)
            ffb_val = getattr(p, "finalFF", None)
            if ffb_val is not None:
                live_point["finalFF"] = round(float(ffb_val), 3)
        except Exception:
            pass

        active_game = self._detect_active_game(getattr(s, "smVersion", ""), getattr(s, "acVersion", ""))
        completed_lap: Optional[Dict[str, Any]] = None

        if status == 2 and not is_in_pit:
            self._poll_realtime_input_activity()
            # Native per-sample off-track flag directly from simulator telemetry (zero geometric guessing)
            _tyres_out = int(getattr(p, "numberOfTyresOut", 0) or 0)
            _min_tyres_off = 3 if active_game == "AC" else 4
            if _tyres_out >= _min_tyres_off and float(p.speedKmh) > 15.0:
                live_point["offTrack"] = 1
            # Finalize pit stop timing if we just exited pit lane
            if self._pit_lane_enter_ts is not None:
                now_ts = time.time()
                if self._pit_service_start_ts is not None:
                    self._pit_service_accum_ms += int((now_ts - self._pit_service_start_ts) * 1000.0)
                    self._pit_service_start_ts = None
                pit_lane_ms = int((now_ts - self._pit_lane_enter_ts) * 1000.0)
                if pit_lane_ms >= 2000:
                    pt = self._pit_box_point or {
                        "dist": round(lap_distance, 2),
                        "x": round(coord_x, 3),
                        "z": round(coord_z, 3),
                    }
                    self._pending_pit_stop = {
                        "pitLaneMs": pit_lane_ms,
                        "serviceMs": self._pit_service_accum_ms,
                        "dist": pt["dist"],
                        "x": pt["x"],
                        "z": pt["z"],
                    }
                self._pit_lane_enter_ts = None
                self._pit_service_accum_ms = 0
                self._pit_box_point = None

            # Detect new session / restart (completedLaps dropped): always start fresh & valid
            current_laps = int(g.completedLaps)
            if self._last_completed_laps is not None and current_laps < self._last_completed_laps:
                self.reset_current_lap()
                self._last_saved_lap_num = -1
                self._lap_started_cleanly = False

            # Track sector transitions
            if g.currentSectorIndex != self._last_sector_index:
                if self._last_sector_index in (0, 1, 2) and g.lastSectorTime > 0:
                    self._sector_times_ms[self._last_sector_index] = int(g.lastSectorTime)
                self._last_sector_index = int(g.currentSectorIndex)

            # Game-specific live invalidation (never invalidate before car is actually moving on track)
            if active_game == "AC":
                # Assetto Corsa 1 does not populate g.isValidLap (always 0); use numberOfTyresOut instead
                sim_invalid = int(getattr(p, "numberOfTyresOut", 0)) >= 3 and float(p.speedKmh) > 15.0
            else:
                sim_invalid = (g.isValidLap == 0) and (int(g.iCurrentTime) > 1500 or float(p.speedKmh) > 25.0)

            if sim_invalid:
                if self._lap_is_valid and self._invalid_point is None:
                    self._invalid_point = {
                        "dist": round(lap_distance, 2),
                        "x": round(coord_x, 3),
                        "z": round(coord_z, 3),
                    }
                    live_point["offTrack"] = 1
                self._lap_is_valid = False

            if self._lap_cross_cooldown > 0:
                self._lap_cross_cooldown -= 1

            # Detect lap crossing - primary: completedLaps counter increment (only near S/F on native-normPos sims)
            # Fallback: normPos wrap (only if completedLaps not updating, e.g. some ACC versions or iRacing out-lap)
            lap_crossed = False
            near_sf = (norm_pos < 0.18 or norm_pos > 0.82) or active_game in (
                "GT7", "Forza", "FH4", "FH5", "FH6", "FH5/6", "F1", "F1 23", "F1 24", "F1 25", "F1 26",
                "DiRT Rally", "DiRT Rally 2.0",
            )
            if self._lap_cross_cooldown == 0:
                if self._last_completed_laps is not None and current_laps > self._last_completed_laps and near_sf:
                    lap_crossed = True
                elif (
                    self._last_completed_laps is not None
                    and current_laps == self._last_completed_laps
                    and self._last_norm_pos is not None
                    and self._last_norm_pos > 0.95
                    and norm_pos < 0.05
                ):
                    # Only use normPos fallback if completedLaps didn't change
                    lap_crossed = True
                elif (
                    # Universal fallback: the sim published a NEW last-lap time while its lap clock just reset
                    self._last_ilast_time is not None
                    and int(g.iLastTime) > 5000
                    and int(g.iLastTime) != self._last_ilast_time
                    and int(g.iCurrentTime) < 5000
                    and len(self._points) >= 60
                ):
                    lap_crossed = True

            rally_mode = active_game == "AC Rally"
            if rally_mode:
                # Point-to-point stage: circuit lap-crossing logic does not apply
                lap_crossed = False
                if not self._points:
                    self._rally_start_ts = time.time()
                if int(g.iCurrentTime) <= 0 and float(p.speedKmh) > 1.0 and self._rally_start_ts:
                    # Some builds never publish the stage clock: synthesize it from wall time
                    live_point["timeMs"] = int((time.time() - self._rally_start_ts) * 1000.0)
                rally_lap = self._rally_stage_step(snap, norm_pos, int(live_point["timeMs"]), coord_x, coord_z)
                if rally_lap is not None:
                    completed_lap = rally_lap

            if lap_crossed:
                # Guard against 1-3 tick desync between completedLaps and normPos wrap (30 ticks = ~0.3s)
                self._lap_cross_cooldown = 30
                # Finalize S3 if available
                if g.lastSectorTime > 0 and self._sector_times_ms[2] == 0:
                    self._sector_times_ms[2] = int(g.lastSectorTime)

                last_pt_time = self._points[-1]["timeMs"] if self._points else 0
                if active_game in ("GT7", "Forza", "FH4", "FH5", "FH6", "FH5/6"):
                    # No native lap-distance channel: distance is integrated from telemetry
                    first_dist = self._points[0]["dist"] if self._points else 0
                    last_dist = self._points[-1]["dist"] if self._points else 0
                    covered_track = (last_dist - first_dist) >= 300.0
                else:
                    # Require full circuit coverage (from near S/F start to near S/F finish)
                    valid_dists = [
                        pt["dist"] for pt in self._points
                        if 0.0 <= pt["dist"] <= track_length * 1.05
                    ]
                    if valid_dists:
                        min_d = min(valid_dists)
                        max_d = max(valid_dists)
                        covered_track = (
                            min_d <= track_length * 0.08
                            and max_d >= track_length * 0.92
                            and (max_d - min_d) >= max(200.0, track_length * 0.88)
                        )
                    else:
                        covered_track = False
                valid_time = (MIN_VALID_LAP_MS <= int(g.iLastTime) < 3_600_000) or (
                    MIN_VALID_LAP_MS <= int(last_pt_time) < 3_600_000
                )
                # Require real S/F line transition (norm_pos wrap) OR >= 75% of circuit distance covered
                real_sf_transition = (
                    self._last_norm_pos is not None
                    and self._last_norm_pos > 0.80
                    and norm_pos < 0.20
                )
                cover_ratio = 1.0
                started_near_sf = True
                if active_game not in ("GT7", "Forza", "FH4", "FH5", "FH6", "FH5/6") and self._points:
                    ds = [pt["dist"] for pt in self._points if 0.0 <= pt["dist"] <= track_length * 1.05]
                    cover_ratio = ((max(ds) - min(ds)) / max(1.0, track_length)) if ds else 0.0
                    started_near_sf = bool(ds) and (min(ds) <= track_length * 0.08)
                moving_samples = sum(1 for pt in self._points if float(pt.get("speed", 0.0)) > 1.0)
                lap_ok = (covered_track or (cover_ratio >= 0.75 and started_near_sf)) and (
                    real_sf_transition or cover_ratio >= 0.75
                )
                # Ignore ghost increments where mLastLapTime <= 0 and real lap duration < 15s
                ghost_reset = int(g.iLastTime) <= 0 and int(last_pt_time) < MIN_VALID_LAP_MS
                if lap_ok and not ghost_reset and moving_samples >= MIN_MOVING_SAMPLES and valid_time:
                    # Fechamento contínuo na linha de chegada: se a coordenada atual do cruzamento é válida
                    # e está a <= 120m do último ponto gravado, anexa o ponto final antes de salvar a volta
                    # para eliminar qualquer lacuna na reta de largada/chegada.
                    if not coord_invalid and self._points:
                        lp = self._points[-1]
                        close_gap = math.hypot(coord_x - float(lp["x"]), coord_z - float(lp["z"]))
                        if 0.25 < close_gap <= 120.0:
                            closing_pt = dict(live_point)
                            closing_pt["dist"] = round(max(float(lp["dist"]), track_length), 2)
                            self._points.append(closing_pt)
                    completed_lap = self._build_and_save_lap(snap)
                    if completed_lap is not None:
                        self._last_saved_lap_num = current_laps
                else:
                    print(
                        f"[LAP SKIPPED] pts={len(self._points)} moving={moving_samples} "
                        f"cover={cover_ratio:.2f} sf={real_sf_transition} "
                        f"clean={self._lap_started_cleanly} time={int(g.iLastTime)}ms/{int(last_pt_time)}ms"
                    )

                # Start new lap cleanly
                self.reset_current_lap()
                self._lap_started_cleanly = True
                self._lap_air_temp = float(p.airTemp)
                self._lap_road_temp = float(p.roadTemp)
                self._lap_tyre_compound = _clean_str(g.tyreCompound) or "dry_compound"
                self._fuel_at_lap_start = round(float(p.fuel), 3)

            # If we just entered track mid-lap, wait for next start/finish crossing
            if self._last_norm_pos is None and norm_pos < 0.05:
                self._lap_started_cleanly = True

            # Detect teleport / Freeroam -> Race transition ONLY mid-lap (never near Start/Finish where iCurrentTime
            # resets 1 tick before completedLaps increments in ACC/AC/LMU/iRacing!)
            if self._points and 0.08 < norm_pos < 0.92:
                prev_pt = self._points[-1]
                jump_dist = math.hypot(coord_x - prev_pt["x"], coord_z - prev_pt["z"])
                freeroam_to_race = (
                    prev_pt["timeMs"] == 0
                    and int(g.iCurrentTime) > 0
                    and active_game in ("Forza", "FH4", "FH5", "FH6", "FH5/6")
                )
                if jump_dist > 150.0 or freeroam_to_race:
                    self.reset_current_lap()
                    self._lap_started_cleanly = True
                    self._lap_air_temp = float(p.airTemp)
                    self._lap_road_temp = float(p.roadTemp)
                    self._fuel_at_lap_start = round(float(p.fuel), 3)

            # Avoid appending a stale end-of-previous-lap point (>85%) as the first point of a brand-new lap
            # (happens in iRacing when LapCompleted increments 1 tick before LapDistPct wraps to 0.0)
            # Strict frame/tick deduplication at millimeter resolution (zero gaps even in tight slow hairpins)
            frame_sig = (int(getattr(p, "packetId", 0)), int(g.iCurrentTime), round(norm_pos, 7), round(coord_x, 4), round(coord_z, 4))
            is_new_frame = frame_sig != self._last_recorded_frame_sig
            # Native 400 Hz Lock-Free Ring Buffer sub-samples (BESTLAPS Evo UE 5.9):
            # Drain EVERY real 2.5ms physics substep into HdLapRecorder (.blap.gz) with zero dropped samples!
            hd_subsamples = getattr(snap, "hd_subsamples", None)
            if hd_subsamples and not coord_invalid and not (rally_mode and self._rally_done):
                self._hd_recorder.push_samples_batch(
                    hd_subsamples,
                    {
                        "game": active_game,
                        "track": _clean_str(s.track),
                        "car": _clean_str(s.carModel),
                        "lapNumber": int(g.completedLaps) + 1,
                    },
                )

            if (
                is_new_frame
                and not coord_invalid
                and not (rally_mode and self._rally_done)
                and not (len(self._points) == 0 and norm_pos > 0.85 and self._lap_started_cleanly and not rally_mode)
            ):
                self._last_recorded_frame_sig = frame_sig
                self._points.append(live_point)
                if len(self._points) > 24000:
                    del self._points[:4000]
                if not hd_subsamples:
                    self._hd_recorder.push_sample(
                        live_point,
                        {
                            "game": active_game,
                            "track": _clean_str(s.track),
                            "car": _clean_str(s.carModel),
                            "lapNumber": int(g.completedLaps) + 1,
                        },
                    )
            self._last_completed_laps = int(g.completedLaps)
            self._last_norm_pos = norm_pos
            self._last_ilast_time = int(g.iLastTime)
        else:
            # Track pit lane & stationary maintenance duration while in pit
            if is_in_pit and status == 2:
                now_ts = time.time()
                if self._pit_lane_enter_ts is None:
                    self._pit_lane_enter_ts = now_ts
                    self._pit_service_accum_ms = 0
                    self._pit_service_start_ts = None
                    self._pit_box_point = {
                        "dist": round(lap_distance, 2),
                        "x": round(coord_x, 3),
                        "z": round(coord_z, 3),
                    }
                if float(p.speedKmh) < 2.0:
                    if self._pit_service_start_ts is None:
                        self._pit_service_start_ts = now_ts
                        self._pit_box_point = {
                            "dist": round(lap_distance, 2),
                            "x": round(coord_x, 3),
                            "z": round(coord_z, 3),
                        }
                else:
                    if self._pit_service_start_ts is not None:
                        self._pit_service_accum_ms += int((now_ts - self._pit_service_start_ts) * 1000.0)
                        self._pit_service_start_ts = None

            # status == 3 is PAUSE: preserve current lap points & state so unpausing resumes seamlessly!
            # Only reset when entering pit lane or leaving live session (OFF=0 / REPLAY=1).
            if is_in_pit or status in (0, 1):
                if active_game == "AC Rally":
                    flushed = self.flush_pending()
                    if flushed is not None:
                        completed_lap = flushed
                self._lap_started_cleanly = False
                self.reset_current_lap()

        return {
            "live": {
                "game": active_game,
                "sessionType": map_session_type(getattr(g, "session", -1)),
                "inputDevice": self._current_realtime_input_device(),
                "status": status,
                "isInPit": is_in_pit,
                "isInPitLane": int(getattr(g, "isInPitLane", 0) or 0) == 1,
                "surfaceGrip": round(float(getattr(g, "surfaceGrip", 1.0) or 1.0), 3),
                "trackGripStatus": int(getattr(g, "trackGripStatus", 2) or 0),
                "rainIntensity": int(getattr(g, "rainIntensity", 0) or 0),
                "mfdFuelToAdd": round(float(getattr(g, "mfdFuelToAdd", 0.0) or 0.0), 2),
                "penalty": int(getattr(g, "penalty", 0) or 0),
                "penaltyTime": round(float(getattr(g, "penaltyTime", 0.0) or 0.0), 2),
                "track": _clean_str(s.track),
                "car": _clean_str(s.carModel),
                "maxRpm": int(getattr(s, "maxRpm", 0) or 0),
                "trackLength": round(track_length, 2),
                "lap": int(g.completedLaps) + 1,
                "currentTimeMs": int(g.iCurrentTime),
                "isValidLap": self._lap_is_valid,
                "airTemp": round(float(p.airTemp), 1),
                "roadTemp": round(float(p.roadTemp), 1),
                # Shallow copy prevents overlay normalizers from mutating recorded points in self._points
                "point": dict(live_point),
            },
            "completed_lap": completed_lap,
        }

    def _current_realtime_input_device(self) -> Optional[str]:
        """Return the active input device detected in real time (switches instantly on input)."""
        if self._active_realtime_device:
            return self._active_realtime_device
        if self._hw_wheel_hits > 0 or self._hw_pad_hits > 0 or self._hw_kb_hits > 0:
            if self._hw_wheel_hits >= self._hw_pad_hits and self._hw_wheel_hits >= self._hw_kb_hits and self._hw_wheel_hits > 0:
                return "Volante"
            if self._hw_pad_hits > self._hw_kb_hits:
                return "Controle"
            return "Teclado"
        return None

    def _poll_realtime_input_activity(self) -> None:
        """Sample actual real-time hardware input activity at ~5Hz during the lap:
        - Keyboard: GetAsyncKeyState on WASD + Arrow keys (instant switch to Teclado)
        - Gamepad: XInputGetState real buttons/triggers/sticks past 20% deadzone (immune to stick drift!)
        """
        if sys.platform != "win32":
            return
        now = time.perf_counter()
        if now - self._last_hw_poll_ts < 0.15:
            return
        self._last_hw_poll_ts = now
        self._input_tracker.poll_windows_activity()

        try:
            import ctypes
            import struct

            # 1. Keyboard driving keys (W, A, S, D, Arrow Left/Up/Right/Down)
            user32 = ctypes.windll.user32
            kb_active = False
            for vk in (0x57, 0x41, 0x53, 0x44, 0x25, 0x26, 0x27, 0x28):
                if user32.GetAsyncKeyState(vk) & 0x8000:
                    kb_active = True
                    break
            if kb_active:
                self._hw_kb_hits += 1
                self._active_realtime_device = "Teclado"
                return

            # 2. XInput gamepad real activity (ignore idle stick drift < 20% deadzone)
            for dll_name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
                try:
                    xinput = ctypes.windll.LoadLibrary(dll_name)
                    buf = ctypes.create_string_buffer(16)
                    for idx in range(4):
                        if xinput.XInputGetState(idx, buf) == 0:
                            _pkt, buttons, lt, rt, lx, ly, rx, ry = struct.unpack("<IHBBhhhh", buf.raw[:16])
                            if (
                                buttons != 0
                                or lt > 25
                                or rt > 25
                                or abs(lx) > 7000
                                or abs(ly) > 7000
                                or abs(rx) > 7000
                                or abs(ry) > 7000
                            ):
                                self._hw_pad_hits += 1
                                self._active_realtime_device = "Controle"
                                return
                    break
                except Exception:
                    continue
        except Exception:
            pass

    def _detect_input_device_hw(self, sorted_points: list) -> str:
        """Detect Volante / Controle / Mouse / Teclado using the active peripheral used
        when the pilot finishes the lap, falling back to lap hardware hits + heuristics."""
        # 0. Active real-time peripheral when completing the lap (100% authoritative)
        if self._active_realtime_device in ("Volante", "Controle", "Teclado", "Mouse"):
            detected = self._active_realtime_device
            self._hw_wheel_hits = 0
            self._hw_pad_hits = 0
            self._hw_kb_hits = 0
            return detected

        # 1. Real-time hardware activity captured during this lap
        if self._hw_wheel_hits > 0 or self._hw_pad_hits > 0 or self._hw_kb_hits > 0:
            if self._hw_wheel_hits >= self._hw_pad_hits and self._hw_wheel_hits > 0:
                detected = "Volante"
            elif self._hw_pad_hits > 0:
                detected = "Controle"
            else:
                detected = "Teclado"
            self._hw_wheel_hits = 0
            self._hw_pad_hits = 0
            self._hw_kb_hits = 0
            return detected

        has_wheel = False
        has_gamepad = False

        if sys.platform == "win32":
            try:
                import ctypes

                # 1. XInput check (Xbox / DualSense via Steam/DS4Windows / XInput controllers)
                for dll_name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
                    try:
                        xinput = ctypes.windll.LoadLibrary(dll_name)
                        buf = ctypes.create_string_buffer(16)
                        for idx in range(4):
                            if xinput.XInputGetState(idx, buf) == 0:
                                has_gamepad = True
                                break
                        break
                    except Exception:
                        continue

                # 2. WinMM joyGetDevCapsW check for wheel vs gamepad device names
                class _JOYCAPSW(ctypes.Structure):
                    _fields_ = [
                        ("wMid", ctypes.c_ushort),
                        ("wPid", ctypes.c_ushort),
                        ("szPname", ctypes.c_wchar * 32),
                        ("wXmin", ctypes.c_uint),
                        ("wXmax", ctypes.c_uint),
                        ("wYmin", ctypes.c_uint),
                        ("wYmax", ctypes.c_uint),
                        ("wZmin", ctypes.c_uint),
                        ("wZmax", ctypes.c_uint),
                        ("wNumButtons", ctypes.c_uint),
                        ("wPeriodMin", ctypes.c_uint),
                        ("wPeriodMax", ctypes.c_uint),
                        ("wRmin", ctypes.c_uint),
                        ("wRmax", ctypes.c_uint),
                        ("wUmin", ctypes.c_uint),
                        ("wUmax", ctypes.c_uint),
                        ("wVmin", ctypes.c_uint),
                        ("wVmax", ctypes.c_uint),
                        ("wCaps", ctypes.c_uint),
                        ("wMaxAxes", ctypes.c_uint),
                        ("wNumAxes", ctypes.c_uint),
                        ("wMaxButtons", ctypes.c_uint),
                        ("szRegKey", ctypes.c_wchar * 32),
                        ("szOEMVxD", ctypes.c_wchar * 260),
                    ]

                wheel_kw = (
                    "wheel", "volante", "steering", "g29", "g920", "g923", "g pro", "logitech",
                    "thrustmaster", "t300", "t248", "t150", "t128", "t500", "ts-pc", "ts-xw",
                    "fanatec", "csl", "moza", "simagic", "simucube", "asetek", "cammus", "pxn",
                )
                pad_kw = (
                    "xbox", "controller", "gamepad", "dualsense", "dualshock",
                    "wireless controller", "playstation", "8bitdo", "xinput",
                )
                winmm = ctypes.windll.winmm
                num_devs = min(16, int(winmm.joyGetNumDevs()))
                caps = _JOYCAPSW()
                for j_id in range(num_devs):
                    if winmm.joyGetDevCapsW(j_id, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                        name = (caps.szPname or "").lower()
                        if any(k in name for k in wheel_kw):
                            has_wheel = True
                        elif any(k in name for k in pad_kw):
                            has_gamepad = True
            except Exception:
                pass

        # Analyze actual lap pedal/steering signal first so Keyboard is ALWAYS detected
        # even if a controller or wheel happens to remain plugged into USB
        binary_ratio = 0.0
        distinct_steers = 0
        if len(sorted_points) >= 30:
            active_pedals = [pt["gas"] for pt in sorted_points if pt["gas"] > 1.0] + [
                pt["brake"] for pt in sorted_points if pt["brake"] > 1.0
            ]
            binary_pedals = sum(1 for v in active_pedals if v < 4.0 or v > 96.0)
            binary_ratio = (binary_pedals / len(active_pedals)) if active_pedals else 0.0
            steers = [pt["steer"] for pt in sorted_points]
            distinct_steers = len({round(s, 1) for s in steers if abs(s) > 0.5})

            # Pure digital 0%/100% pedals + low distinct steering angles = Keyboard
            if binary_ratio >= 0.90 and distinct_steers < 40:
                return "Teclado"

        # Hardware-first decision for analog inputs
        if has_wheel and not has_gamepad:
            return "Volante"
        if has_gamepad and not has_wheel:
            return "Controle"

        if has_wheel and has_gamepad:
            return "Controle" if (distinct_steers < 120 or binary_ratio > 0.78) else "Volante"

        # Neither wheel nor gamepad connected -> Mouse steering vs Keyboard
        if binary_ratio > 0.85 and distinct_steers >= 40:
            return "Mouse"
        return "Teclado"

    def _build_and_save_lap(self, snap: ACCSnapshot, force_time_ms: int = 0) -> Optional[Dict[str, Any]]:
        g = snap.graphics
        s = snap.static

        track = _clean_str(s.track) or "unknown_track"
        car = _clean_str(s.carModel) or "unknown_car"
        track_length = float(s.trackSPlineLength) if s.trackSPlineLength > 10.0 else 5000.0
        # Normalize any leading stale pre-reset timeMs (e.g. iRacing ~0.5s LapCurrentLapTime reset lag at S/F)
        # so charts, delta, and S1/S2/S3 interpolation always see a clean monotonic 0 -> lap_time_ms timeline!
        if len(self._points) >= 10:
            reset_idx = -1
            check_limit = min(len(self._points) - 1, 90)
            for idx_t in range(1, check_limit):
                prev_t = int(self._points[idx_t - 1].get("timeMs", 0) or 0)
                cur_t = int(self._points[idx_t].get("timeMs", 0) or 0)
                if prev_t > 5000 and cur_t < 2500 and (prev_t - cur_t) > 4000:
                    reset_idx = idx_t
                    break
            if reset_idx > 0:
                anchor_t = int(self._points[reset_idx].get("timeMs", 0) or 0)
                anchor_d = max(1.0, float(self._points[reset_idx].get("dist", 1.0) or 1.0))
                for idx_t in range(reset_idx):
                    d_i = max(0.0, float(self._points[idx_t].get("dist", 0.0) or 0.0))
                    self._points[idx_t]["timeMs"] = int(round(anchor_t * min(1.0, d_i / anchor_d)))

        last_pt_time = int(self._points[-1]["timeMs"]) if self._points else 0
        # Sub-millisecond Start/Finish crossing extrapolation when falling back to point timestamps
        extrapolated_last_ms = last_pt_time
        if self._points:
            last_pt = self._points[-1]
            last_np = float(last_pt.get("normPos", 0.0) or 0.0)
            last_spd_kmh = float(last_pt.get("speed", 0.0) or 0.0)
            if 0.90 <= last_np < 0.9999 and last_spd_kmh > 5.0:
                rem_m = (1.0 - last_np) * track_length
                extra_ms = (rem_m / (last_spd_kmh / 3.6)) * 1000.0
                if 0.0 < extra_ms < 1500.0:
                    extrapolated_last_ms = int(round(last_pt_time + extra_ms))

        if force_time_ms and force_time_ms > 0:
            lap_time_ms = int(round(force_time_ms))
        else:
            sim_last = int(g.iLastTime)
            sim_last_valid = MIN_VALID_LAP_MS <= sim_last < 3_600_000
            extrap_valid = MIN_VALID_LAP_MS <= extrapolated_last_ms < 3_600_000
            # Guard against stale iLastTime from previous lap when iRacing's LapLastLapTime lags LapDistPct wrap
            if (
                sim_last_valid
                and extrap_valid
                and abs(sim_last - extrapolated_last_ms) > max(2000, int(extrapolated_last_ms * 0.15))
            ):
                lap_time_ms = extrapolated_last_ms
            else:
                lap_time_ms = sim_last if sim_last_valid else extrapolated_last_ms

        # Universal hard guard against ghost / micro-laps (< 15.0s or < 50 moving samples)
        moving_samples = sum(1 for pt in self._points if float(pt.get("speed", 0.0)) > 1.0)
        if lap_time_ms < MIN_VALID_LAP_MS or moving_samples < MIN_MOVING_SAMPLES:
            print(
                f"[LAP REJECTED MICRO-LAP] time={lap_time_ms}ms moving={moving_samples} "
                f"pts={len(self._points)} track={track}"
            )
            return None

        # Ensure sector times sum consistently with millisecond precision
        s1, s2, s3 = self._sector_times_ms
        # ACC/AC publish lastSectorTime as CUMULATIVE splits (S1, S1+S2): convert to individual sectors
        if s1 > 0 and s2 > s1 and (lap_time_ms - s2) > 0:
            if (lap_time_ms - s1 - s2) < lap_time_ms * 0.12:
                cum2 = s2
                s2 = cum2 - s1
                s3 = lap_time_ms - cum2
        if s1 > 0 and s2 > 0 and s3 <= 0:
            s3 = max(1, lap_time_ms - s1 - s2)
        elif s1 == 0 or s2 == 0 or s3 == 0:
            # Interpolate exact millisecond S1/S2/S3 from recorded telemetry distance instead of coarse 33/34/33%
            def _interp_ms_at_ratio(pts_list: List[Dict[str, Any]], ratio01: float) -> Optional[int]:
                if len(pts_list) < 6:
                    return None
                d0 = float(pts_list[0].get("dist", 0.0) or 0.0)
                d_end = float(pts_list[-1].get("dist", 0.0) or 0.0)
                t0 = float(pts_list[0].get("timeMs", 0.0) or 0.0)
                t_end = float(pts_list[-1].get("timeMs", 0.0) or 0.0)
                if d_end - d0 < 50.0 or t_end - t0 < 500.0:
                    return None
                target_d = d0 + ratio01 * (d_end - d0)
                scale = float(lap_time_ms) / max(1.0, t_end - t0)
                for idx_i in range(1, len(pts_list)):
                    da = float(pts_list[idx_i - 1].get("dist", 0.0) or 0.0)
                    db = float(pts_list[idx_i].get("dist", 0.0) or 0.0)
                    if db >= target_d:
                        ta = float(pts_list[idx_i - 1].get("timeMs", 0.0) or 0.0)
                        tb = float(pts_list[idx_i].get("timeMs", 0.0) or 0.0)
                        frac = (target_d - da) / (db - da) if (db - da) > 1e-6 else 0.0
                        frac = max(0.0, min(1.0, frac))
                        return int(round(((ta + (tb - ta) * frac) - t0) * scale))
                return None

            t_s1 = _interp_ms_at_ratio(self._points, 1.0 / 3.0)
            t_s2 = _interp_ms_at_ratio(self._points, 2.0 / 3.0)
            if t_s1 is not None and t_s2 is not None and 0 < t_s1 < t_s2 < lap_time_ms:
                s1 = t_s1
                s2 = t_s2 - t_s1
                s3 = max(1, lap_time_ms - s1 - s2)
            else:
                s1 = int(round(lap_time_ms / 3.0))
                s2 = int(round((lap_time_ms * 2.0) / 3.0)) - s1
                s3 = max(1, lap_time_ms - s1 - s2)

        # Keep exact chronological trajectory (strip only S/F wrap-around boundary glitches)
        cleaned_points: List[Dict[str, Any]] = []
        for pt in self._points:
            cur_d = pt["dist"]
            if not cleaned_points:
                # Never start the lap with a stale end-of-previous-lap point (>85% of track),
                # otherwise the wrap-around guard below would drop the entire first 15% of the lap!
                if cur_d > track_length * 0.85:
                    continue
            else:
                prev_d = cleaned_points[-1]["dist"]
                # Ignore wrap-around jump back to start line at the very end of the lap
                if prev_d > track_length * 0.85 and cur_d < track_length * 0.15:
                    continue
                # Ignore stale end-of-previous-lap point at the very start of the lap
                if len(cleaned_points) < 10 and cur_d > track_length * 0.85:
                    continue
            cleaned_points.append(pt)
        sorted_points = cleaned_points if len(cleaned_points) >= 10 else self._points

        # Compute exact real track length from recorded (x, z) trajectory for games without native spline length
        # (GT7, Forza Motorsport, Forza Horizon 4/5/6) or whenever track_length fell back to 5000m
        # Strip leading/trailing (0,0) or teleport-jump outlier points (e.g. iRacing Lap 1 before GPS lock)
        if len(sorted_points) >= 20:
            trim_start = 0
            max_head = min(20, len(sorted_points) - 10)
            for idx_p in range(max_head):
                p_cur = sorted_points[idx_p]
                p_nxt = sorted_points[idx_p + 1]
                jump = math.hypot(float(p_nxt["x"]) - float(p_cur["x"]), float(p_nxt["z"]) - float(p_cur["z"]))
                if jump > 60.0:
                    trim_start = idx_p + 1
            if trim_start > 0:
                sorted_points = sorted_points[trim_start:]

            trim_end = len(sorted_points)
            min_tail = max(10, len(sorted_points) - 15)
            for idx_p in range(len(sorted_points) - 1, min_tail, -1):
                p_cur = sorted_points[idx_p]
                p_prv = sorted_points[idx_p - 1]
                jump = math.hypot(float(p_cur["x"]) - float(p_prv["x"]), float(p_cur["z"]) - float(p_prv["z"]))
                if jump > 60.0:
                    trim_end = idx_p
            if trim_end < len(sorted_points):
                sorted_points = sorted_points[:trim_end]

        # Closed-loop closure correction for iRacing (eliminates any residual dead-reckoning drift on closed circuits)
        game_name = self._detect_active_game(getattr(s, "smVersion", ""), getattr(s, "acVersion", ""))
        if game_name == "iRacing" and len(sorted_points) >= 60:
            x0, z0 = float(sorted_points[0]["x"]), float(sorted_points[0]["z"])
            xn, zn = float(sorted_points[-1]["x"]), float(sorted_points[-1]["z"])
            err_x = xn - x0
            err_z = zn - z0
            closure_err = math.hypot(err_x, err_z)
            if 1.5 < closure_err < 120.0:
                denom = float(len(sorted_points) - 1)
                has_gps_ends = (
                    "lat" in sorted_points[0]
                    and "lon" in sorted_points[0]
                    and "lat" in sorted_points[-1]
                    and "lon" in sorted_points[-1]
                )
                err_lat = (
                    float(sorted_points[-1]["lat"]) - float(sorted_points[0]["lat"])
                    if has_gps_ends
                    else 0.0
                )
                err_lon = (
                    float(sorted_points[-1]["lon"]) - float(sorted_points[0]["lon"])
                    if has_gps_ends
                    else 0.0
                )
                for idx_p, pt in enumerate(sorted_points):
                    frac = idx_p / denom
                    pt["x"] = round(float(pt["x"]) - err_x * frac, 3)
                    pt["z"] = round(float(pt["z"]) - err_z * frac, 3)
                    if has_gps_ends and "lat" in pt and "lon" in pt:
                        pt["lat"] = round(float(pt["lat"]) - err_lat * frac, 7)
                        pt["lon"] = round(float(pt["lon"]) - err_lon * frac, 7)

            # For legacy iRacing tracks without live 60Hz Lat/Lon/Alt (all alt == 0), dead-reckoning starts at
            # (0, 0) in the pit box instead of TrackLatitude/TrackLongitude. Recenter the lap's bounding-box
            # center onto (0, 0) = (TrackLatitude, TrackLongitude) so it lands directly over the Google Maps asphalt!
            all_zero_alt = all(abs(float(pt.get("alt", 0.0) or 0.0)) < 1e-4 for pt in sorted_points)
            has_gps_all = all("lat" in pt and "lon" in pt for pt in sorted_points)
            if all_zero_alt and has_gps_all:
                xs = [float(pt["x"]) for pt in sorted_points]
                zs = [float(pt["z"]) for pt in sorted_points]
                cx = (min(xs) + max(xs)) * 0.5
                cz = (min(zs) + max(zs)) * 0.5
                if 5.0 < math.hypot(cx, cz) < 400.0:
                    ref_lat = float(sorted_points[0]["lat"])
                    cos_o = max(1e-6, math.cos(math.radians(ref_lat)))
                    d_lat = cz / 111320.0
                    d_lon = -cx / (111320.0 * cos_o)
                    for pt in sorted_points:
                        pt["x"] = round(float(pt["x"]) - cx, 3)
                        pt["z"] = round(float(pt["z"]) - cz, 3)
                        pt["lat"] = round(float(pt["lat"]) + d_lat, 7)
                        pt["lon"] = round(float(pt["lon"]) + d_lon, 7)

        if game_name in ("GT7", "Forza", "FH4", "FH5", "FH6", "FH5/6", "BeamNG.drive", "KartKraft", "EA SPORTS WRC", "RBR") or abs(track_length - 5000.0) < 0.01:
            path_len = 0.0
            for idx_p in range(1, len(sorted_points)):
                dx = sorted_points[idx_p]["x"] - sorted_points[idx_p - 1]["x"]
                dz = sorted_points[idx_p]["z"] - sorted_points[idx_p - 1]["z"]
                seg = math.hypot(dx, dz)
                if seg < 100.0:  # ignore any single-tick glitch
                    path_len += seg
            if path_len > 200.0:
                track_length = path_len
                # Rescale point dist values to match real path length cleanly
                cum = 0.0
                sorted_points[0]["dist"] = 0.0
                for idx_p in range(1, len(sorted_points)):
                    dx = sorted_points[idx_p]["x"] - sorted_points[idx_p - 1]["x"]
                    dz = sorted_points[idx_p]["z"] - sorted_points[idx_p - 1]["z"]
                    seg = math.hypot(dx, dz)
                    if seg < 100.0:
                        cum += seg
                    sorted_points[idx_p]["dist"] = round(cum, 3)

        # Detect input device (type, brand, model, label) per lap using real hardware activity + VID/PID/OEMName
        distinct_steers = len({round(pt.get("steer", 0.0), 1) for pt in sorted_points if abs(pt.get("steer", 0.0)) > 0.5})
        active_pedals = [pt.get("gas", 0.0) for pt in sorted_points if pt.get("gas", 0.0) > 1.0] + [
            pt.get("brake", 0.0) for pt in sorted_points if pt.get("brake", 0.0) > 1.0
        ]
        binary_ratio = (
            sum(1 for v in active_pedals if v < 4.0 or v > 96.0) / len(active_pedals)
            if active_pedals
            else 0.0
        )
        detected_dev: DetectedInputDevice = self._input_tracker.resolve_lap_device(
            distinct_steers=distinct_steers,
            binary_pedal_ratio=binary_ratio,
        )
        self._input_tracker.reset_lap()
        input_device = detected_dev.device_label
        steward_summary = self._incident_detector.get_summary()
        steward_summary["tournamentIntegrity"] = self._tournament_detector.get_lap_integrity_summary()
        validity_dict = self._validity_tracker.state.to_dict()
        steward_summary["validityState"] = validity_dict
        steward_summary["xpEligible"] = bool(self._validity_tracker.state.xp_eligible)
        race_pos = int(getattr(g, "position", 0) or 0)

        track_config = _clean_str(getattr(s, "trackConfiguration", "") or "")
        lap_data = {
            "id": str(uuid.uuid4()),
            "game": self._detect_active_game(getattr(s, "smVersion", ""), getattr(s, "acVersion", "")),
            "sessionType": map_session_type(getattr(g, "session", -1)) or None,
            "inputDevice": input_device,
            "device_type": detected_dev.device_type,
            "device_brand": detected_dev.device_brand or None,
            "device_model": detected_dev.device_model or None,
            "device_label": detected_dev.device_label,
            "lapNumber": int(g.completedLaps),
            "racePosition": race_pos if race_pos > 0 else None,
            "incidentsCount": steward_summary["incidentsCount"],
            "incidentsLog": steward_summary["incidentsLog"],
            "cleanlinessScore": steward_summary["cleanlinessScore"],
            "track": track,
            "trackConfiguration": track_config or None,
            "car": car,
            "trackLength": round(track_length, 2),
            "lapTimeMs": lap_time_ms,
            "sectorsMs": [s1, s2, s3],
            "isValidLap": self._lap_is_valid,
            "invalidPoint": self._invalid_point,
            "pitStop": self._pending_pit_stop,
            "airTemp": round(self._lap_air_temp or float(snap.physics.airTemp), 1),
            "roadTemp": round(self._lap_road_temp or float(snap.physics.roadTemp), 1),
            "tyreCompound": self._lap_tyre_compound or "dry_compound",
            "recordedAt": datetime.now(timezone.utc).isoformat(),
            # Fuel summary: fuel at the S/F line start and end of this lap
            "fuelStart": self._fuel_at_lap_start,
            "fuelEnd": round(float(snap.physics.fuel), 3),
            "fuelUsed": round(max(0.0, self._fuel_at_lap_start - float(snap.physics.fuel)), 3),
            "fuelXLap": round(float(snap.graphics.fuelXLap), 3),
            "tyreWear": [round(float(snap.physics.tyreWear[i]), 2) for i in range(4)],
            "points": sorted_points,
        }

        filename = (
            f"ACC_{_sanitize_filename(track)}_{_sanitize_filename(car)}_"
            f"{_format_lap_time_filename(lap_time_ms)}.json"
        )
        filepath = self.laps_dir / filename
        hd_packet = self._hd_recorder.finalize_lap(lap_data["id"], lap_time_ms)
        if hd_packet is not None:
            lap_data["hdPacket"] = hd_packet
            lap_data["hdSampleRateHz"] = hd_packet["sampleRateHz"]
            lap_data["hdChannels"] = hd_packet["channels"]
            lap_data["hdSizeBytes"] = hd_packet["sizeBytes"]

        # Non-blocking local backup write + keep only 15 latest local JSON files (zero S/F stutter & bounded disk/RAM)
        try:
            import threading as _th
            _lap_copy = {k: v for k, v in lap_data.items() if k != "hdPacket"}
            _laps_dir = self.laps_dir

            def _write_backup() -> None:
                try:
                    with open(filepath, "w", encoding="utf-8") as f:
                        json.dump(_lap_copy, f, separators=(",", ":"))
                    existing = sorted(_laps_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
                    for old_p in existing[15:]:
                        old_p.unlink(missing_ok=True)
                except Exception:
                    pass

            _th.Thread(target=_write_backup, daemon=True).start()
        except Exception:
            pass

        print(
            f"[LAP SAVED] {track} | {car} | {lap_time_ms / 1000:.3f}s | "
            f"Valid={self._lap_is_valid} | Points={len(sorted_points)} -> {filepath.name}"
        )

        self._pending_pit_stop = None
        return lap_data
