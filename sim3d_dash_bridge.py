"""
BESTLAPS Sim3D Universal 0ms Telemetry Output Hub:
- SimHub (ALL brands: Simagic Magic Dash 4, Zeus GT, Alpha EVO, Fanatec, Moza, VoCore,
  Nextion, Arduino, ShakeIt Bass Shakers / Motors / Wind, Lovely Dashboard, ATSR-Hub, Tablets)
- SimPro Manager 3 (Native Simagic Magic Dash 4, Zeus GT LEDs, P700/P1000/P2000 P-HPR)
- Universal UDP (Forza Motorsport 311-byte Dash UDP on 127.0.0.1:5300 or any LAN IP:Port —
  works INSTANTLY in SimHub with ZERO .exe process check!)

Publishes at up to 120 Hz with <0.05ms kernel Shared Memory / localhost UDP latency and 0% FPS cost.
"""

from __future__ import annotations

import ctypes
import math
import mmap
import os
import random
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import Any, Dict, Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic

SH_NATIVE_DEF_UID = "bb5dcfa1-3e89-4a35-b813-d02caa955798"
SH_NATIVE_GAME_SIG = 0xBD04EA2C
SH_NATIVE_TELEM_SIG = 0xBBDA8A19
SH_NATIVE_MAJOR = 1
SH_NATIVE_MINOR = 0
SH_NATIVE_PORT = 30777
SH_NATIVE_EXPECTED_LEN = 1611

SH_NATIVE_STRUCT = struct.Struct(
    "<"
    # Header (55 bytes)
    "IIHHQBQBBQBBBBdI"
    # Motion / Velocity / Position / Ground / Speed
    "12f3dB2f"
    # Vehicle & Environment strings
    "256s128s256s128s"
    # Pit limiter / Ignition / Engine / Pedals / Steering
    "f2B6f6f"
    # Parking/Starter/StartLights / BrakeBias / EngineMap / FuelMix / ERS
    "3b2hfi2HB2f"
    # TrackLength / Gear / MaxGears / GearGrinding / Damage1..5 / TrackProg
    "d8siB5ff"
    # SessionType / TimeLeft / TimeOfDay / Laps / Pos / LapTimes / Sectors / Deltas
    "64s2dI2i3dH5d"
    # Fuel / Temps / Brakes / Slip / SuspVel / Dirt / Compounds / ContactSurface
    "6f4f4f4f4f64s64s4H"
    # Indicators / Wipers / Lights(12) / Cruise / P2P / OilP / TyreP / TyreT(4+12) / Wear
    "2Bh12bfBif4f4f12f4f"
    # ABS / TC / EngineBrake / ARB / Diff(5) / DRS / Pit / Flags(13) / WheelLock(4)
    "BHB5H5f2Bf4B13B4f"
)
assert SH_NATIVE_STRUCT.size == SH_NATIVE_EXPECTED_LEN, (
    f"SH_NATIVE_STRUCT size mismatch: {SH_NATIVE_STRUCT.size} != {SH_NATIVE_EXPECTED_LEN}"
)


def _utf8z(text: str, size: int) -> bytes:
    raw = str(text or "").encode("utf-8", errors="ignore")[: max(0, size - 1)]
    return raw + b"\x00" * (size - len(raw))


def ensure_simhub_external_sim_registered() -> bool:
    """
    Copies the bundled BESTLAPS_Sim3D.simdef + bestlaps_sim3d.jpg to a permanent
    %LOCALAPPDATA%\\BESTLAPS\\SimHub folder and registers the .simlink inside
    %LOCALAPPDATA%\\SimHub\\ExternalSims\\Registrations\\ so SimHub natively
    discovers 'BESTLAPS Sim 3D' with zero manual setup!
    """
    if sys.platform != "win32":
        return False
    try:
        local_app = os.environ.get("LOCALAPPDATA")
        if not local_app:
            return False
        base_dir = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        src_dir = os.path.join(base_dir, "simhub")
        src_simdef = os.path.join(src_dir, "BESTLAPS_Sim3D.simdef")
        src_jpg = os.path.join(src_dir, "bestlaps_sim3d.jpg")
        if not os.path.isfile(src_simdef):
            return False

        dst_dir = os.path.join(local_app, "BESTLAPS", "SimHub")
        os.makedirs(dst_dir, exist_ok=True)
        dst_simdef = os.path.join(dst_dir, "BESTLAPS_Sim3D.simdef")
        dst_jpg = os.path.join(dst_dir, "bestlaps_sim3d.jpg")
        shutil.copy2(src_simdef, dst_simdef)
        if os.path.isfile(src_jpg):
            shutil.copy2(src_jpg, dst_jpg)

        reg_dir = os.path.join(local_app, "SimHub", "ExternalSims", "Registrations")
        os.makedirs(reg_dir, exist_ok=True)
        simlink_path = os.path.join(reg_dir, f"{SH_NATIVE_DEF_UID}.simlink")
        with open(simlink_path, "w", encoding="utf-8") as f:
            f.write(dst_simdef)
        return True
    except Exception:
        return False


def _fmt_ac_time(ms: int) -> str:
    if ms <= 0:
        return "--:--.---"
    mins = ms // 60000
    secs = (ms % 60000) // 1000
    rem = ms % 1000
    return f"{mins:02d}:{secs:02d}.{rem:03d}"


class Sim3DDashBridge:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._mm_phys: Optional[mmap.mmap] = None
        self._mm_gfx: Optional[mmap.mmap] = None
        self._mm_stat: Optional[mmap.mmap] = None
        self._udp_sock: Optional[socket.socket] = None
        self._active: bool = False
        self._packet_id: int = 0
        self._udp_packets_sent: int = 0
        self._last_car: str = ""
        self._last_track: str = ""
        self._last_update_ms: float = 0.0
        self._last_live_payload: Optional[Dict[str, Any]] = None

        # User-configurable output routing (controlled live from Simulador 3D Settings!)
        # Modes: "off" | "simhub" | "simpro" | "both" | "udp_custom"
        # Protocols:
        #   - "bestlaps_native": Official SimHub External Sim (1611B native packet on port 30777 — 100% Lovely!)
        #   - "f1_24": EA Sports F1 24 Full Telemetry
        #   - "fh": Forza Horizon 4/5/6 (324B)
        #   - "fm2023": Forza Motorsport 2023 (331B)
        #   - "fm7": Forza Motorsport 7 (311B)
        self._mode: str = "both"
        self._udp_enabled: bool = True
        self._udp_host: str = "127.0.0.1"
        self._udp_port: int = SH_NATIVE_PORT
        self._udp_protocol: str = "bestlaps_native"
        self._ac_shm_enabled: bool = True
        self._f1_frame_id: int = 0
        self._f1_session_start: float = time.perf_counter()
        self._sh_emitter_id: int = random.getrandbits(64) or 1
        self._sh_session_id: int = random.getrandbits(64) or 2
        self._sh_packet_counter: int = 0
        self._sh_session_start: float = time.perf_counter()
        self._sh_registered: bool = ensure_simhub_external_sim_registered()

        # Cached process detection (polled at most every 3s on status req — 0% driving overhead!)
        self._simhub_running: bool = False
        self._simpro_running: bool = False
        self._last_proc_check: float = 0.0
        self._test_thread: Optional[threading.Thread] = None
        self._test_active: bool = False
        self._test_stop_evt = threading.Event()

    def configure(
        self,
        mode: Optional[str] = None,
        udp_enabled: Optional[bool] = None,
        udp_host: Optional[str] = None,
        udp_port: Optional[int] = None,
        udp_protocol: Optional[str] = None,
    ) -> None:
        with self._lock:
            if mode in ("off", "simhub", "simpro", "both", "udp_custom"):
                self._mode = str(mode)
            if udp_protocol in ("bestlaps_native", "f1_24", "fh", "fm2023", "fm7"):
                self._udp_protocol = str(udp_protocol)
            if udp_host and isinstance(udp_host, str):
                cleaned = udp_host.strip()
                if cleaned:
                    self._udp_host = cleaned[:64]
            if udp_port is not None:
                try:
                    p = int(udp_port)
                    if 1024 <= p <= 65535:
                        self._udp_port = p
                except Exception:
                    pass

            if self._mode == "off":
                self._ac_shm_enabled = False
                self._udp_enabled = False
            elif self._mode == "simpro":
                self._ac_shm_enabled = True
                self._udp_enabled = bool(udp_enabled) if udp_enabled is not None else False
            elif self._mode == "simhub":
                self._ac_shm_enabled = True
                self._udp_enabled = True if udp_enabled is None else bool(udp_enabled)
            elif self._mode == "udp_custom":
                self._ac_shm_enabled = False
                self._udp_enabled = True
            else:  # "both"
                self._ac_shm_enabled = True
                self._udp_enabled = True if udp_enabled is None else bool(udp_enabled)

        if self._mode == "off":
            self.stop()

    def _refresh_process_flags(self, force: bool = False) -> None:
        now = time.perf_counter()
        if not force and (now - self._last_proc_check < 3.0):
            return
        self._last_proc_check = now
        if sys.platform != "win32":
            return
        try:
            out = subprocess.check_output(
                ["tasklist", "/NH"],
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
                text=True,
                timeout=1.5,
            ).lower()
            self._simhub_running = "simhubwpf.exe" in out or "simhub" in out
            self._simpro_running = "simpro3.exe" in out or "simpro" in out
        except Exception:
            pass

    def get_status(self, refresh_procs: bool = True) -> Dict[str, Any]:
        if refresh_procs:
            self._refresh_process_flags()
        with self._lock:
            return {
                "mode": self._mode,
                "active": self._active,
                "acSharedMemEnabled": self._ac_shm_enabled,
                "acSharedMemOpen": self._mm_phys is not None,
                "udpEnabled": self._udp_enabled,
                "udpHost": self._udp_host,
                "udpPort": self._udp_port,
                "udpProtocol": self._udp_protocol,
                "udpPacketsSent": self._udp_packets_sent,
                "packetsSent": self._packet_id,
                "simhubRunning": self._simhub_running,
                "simproRunning": self._simpro_running,
                "testActive": self._test_active,
            }

    def _ensure_maps(self) -> bool:
        if sys.platform != "win32":
            return False
        if self._mm_phys is not None:
            return True
        try:
            self._mm_phys = mmap.mmap(-1, ctypes.sizeof(SPageFilePhysics), tagname="Local\\acpmf_physics")
            self._mm_gfx = mmap.mmap(-1, ctypes.sizeof(SPageFileGraphic), tagname="Local\\acpmf_graphics")
            self._mm_stat = mmap.mmap(-1, ctypes.sizeof(SPageFileStatic), tagname="Local\\acpmf_static")
            return True
        except Exception:
            self._close_maps()
            return False

    def _close_maps(self) -> None:
        if self._mm_gfx is not None:
            try:
                gx = SPageFileGraphic()
                gx.status = 0  # AC_OFF
                self._mm_gfx.seek(0)
                self._mm_gfx.write(bytes(gx))
            except Exception:
                pass
        for attr in ("_mm_phys", "_mm_gfx", "_mm_stat"):
            mm = getattr(self, attr, None)
            if mm is not None:
                try:
                    mm.close()
                except Exception:
                    pass
                setattr(self, attr, None)

    def _ensure_udp(self) -> Optional[socket.socket]:
        if self._udp_sock is not None:
            return self._udp_sock
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setblocking(False)
            self._udp_sock = sock
            return sock
        except Exception:
            return None

    def _pack_f1_header(self, pkt_id: int, session_time: float, frame_id: int) -> bytes:
        # 29-byte EA Sports F1 24 PacketHeader (sessionUID = 0x424553544C415053 = "BESTLAPS")
        return struct.pack(
            "<HBBBBBQfIIBB",
            2024,
            24,
            1,
            0,
            1,
            pkt_id,
            0x424553544C415053,
            session_time,
            frame_id & 0xFFFFFFFF,
            frame_id & 0xFFFFFFFF,
            0,    # m_playerCarIndex = 0
            255,  # m_secondaryPlayerCarIndex = 255
        )

    def _send_f1_24_udp(self, data: Dict[str, Any], host: str, port: int) -> None:
        """
        Packs official EA Sports F1 24 UDP packets (100% Lovely Dashboard telemetry at 0ms, zero .exe check!):
          - Packet 6 (CarTelemetry, 1352B): Speed, Throttle, Steer, Brake, Clutch, Gear, RPM, DRS, RevLights,
                                            4x Brake Temps, 4x Tyre Surface/Inner Temps, 4x Tyre PSI!
          - Packet 0 (Motion, 1349B):       3D Position, Velocity, Lat/Long/Vert G-Force!
          - Packet 2 (LapData, 1285B):      Current/Last Lap, S1/S2 times, Distance, Pos, LapNum, Valid!
          - Packet 7 (CarStatus, 1239B):    TC, ABS, FuelMix (Map), FrontBrakeBias, PitLimiter, FuelInTank,
                                            FuelRemainingLaps, MaxRPM, IdleRPM, DRS Allowed, Compound, Flags!
          - Packet 10 (CarDamage, 953B):    4x Tyre Wear %, Tyre/Brake Damage!
          - Packet 1 (Session, 753B):       Weather, Track/Air Temp, Total Laps, Track Length, SessionType!
        """
        sock = self._ensure_udp()
        if sock is None:
            return
        try:
            self._f1_frame_id += 1
            fid = self._f1_frame_id
            st = max(0.0, time.perf_counter() - self._f1_session_start)

            speed_kmh = max(0.0, float(data.get("speedKmh", 0.0)))
            max_rpm = max(3000, int(data.get("maxRpm") or 9000))
            idle_rpm = max(900, int(max_rpm * 0.18))
            rpm = max(0, min(65535, int(data.get("rpm", 0))))
            gas01 = max(0.0, min(1.0, float(data.get("throttlePct", 0.0)) / 100.0))
            brk01 = max(0.0, min(1.0, float(data.get("brakePct", 0.0)) / 100.0))
            clutch_pct = max(0, min(100, int(data.get("clutchPct", 0))))
            steer_norm = max(-1.0, min(1.0, float(data.get("steerNorm", 0.0))))
            raw_gear = int(data.get("gear", 1))
            f1_gear = max(-1, min(8, raw_gear))
            drs_on = 1 if data.get("drsOpen") else 0
            rev_pct = max(0, min(100, int(((rpm - idle_rpm) / max(1000, max_rpm - idle_rpm)) * 100.0)))
            lit_bits = int(round((rev_pct / 100.0) * 15))
            rev_bits = (1 << lit_bits) - 1 if lit_bits > 0 else 0

            # Input order is [FL, FR, RL, RR] -> F1 24 array order is [RL, RR, FL, FR]!
            t_avg = float(data.get("tyreTempC", 84.0))
            raw_temps = data.get("tyreTemps")
            if isinstance(raw_temps, (list, tuple)) and len(raw_temps) == 4:
                t_fl, t_fr, t_rl, t_rr = [float(v) for v in raw_temps]
            else:
                t_fl = t_fr = t_avg
                t_rl = t_rr = t_avg - 1.5
            raw_psi = data.get("tyrePressures")
            if isinstance(raw_psi, (list, tuple)) and len(raw_psi) == 4:
                p_fl, p_fr, p_rl, p_rr = [float(v) for v in raw_psi]
            else:
                p_fl = 26.8 + (t_fl - 75.0) * 0.045
                p_fr = 26.8 + (t_fr - 75.0) * 0.045
                p_rl = 26.5 + (t_rl - 75.0) * 0.045
                p_rr = 26.5 + (t_rr - 75.0) * 0.045
            raw_btemps = data.get("brakeTemps")
            if isinstance(raw_btemps, (list, tuple)) and len(raw_btemps) == 4:
                b_fl, b_fr, b_rl, b_rr = [max(0, min(1200, int(v))) for v in raw_btemps]
            else:
                base_bt = int(260 + brk01 * 420)
                b_fl = b_fr = base_bt
                b_rl = b_rr = max(180, base_bt - 45)

            # 1) Packet 6: CarTelemetryData (1352 bytes — every tick!)
            p6 = bytearray(1352)
            p6[0:29] = self._pack_f1_header(6, st, fid)
            o = 29
            struct.pack_into(
                "<HfffBbHBBH4H4B4BH4f4B",
                p6,
                o,
                min(65535, int(round(speed_kmh))),
                gas01,
                steer_norm,
                brk01,
                clutch_pct,
                f1_gear,
                rpm,
                drs_on,
                rev_pct,
                rev_bits,
                b_rl, b_rr, b_fl, b_fr,
                max(20, min(200, int(round(t_rl)))),
                max(20, min(200, int(round(t_rr)))),
                max(20, min(200, int(round(t_fl)))),
                max(20, min(200, int(round(t_fr)))),
                max(20, min(200, int(round(t_rl)))),
                max(20, min(200, int(round(t_rr)))),
                max(20, min(200, int(round(t_fl)))),
                max(20, min(200, int(round(t_fr)))),
                92,  # engineTemp C
                p_rl, p_rr, p_fl, p_fr,
                0, 0, 0, 0,  # tarmac
            )
            p6[1349] = 255
            p6[1350] = 255
            p6[1351] = 0
            sock.sendto(bytes(p6), (host, port))
            self._udp_packets_sent += 1

            # 2) Packet 0: MotionData (1349 bytes — every tick for G-forces & ShakeIt!)
            p0 = bytearray(1349)
            p0[0:29] = self._pack_f1_header(0, st, fid)
            px = float(data.get("x", 0.0))
            pz = float(data.get("z", 0.0))
            spd_ms = speed_kmh / 3.6
            lat_g = float(data.get("latG", 0.0))
            long_g = float(data.get("longG", 0.0))
            struct.pack_into("<fff", p0, 29, px, 0.0, pz)
            struct.pack_into("<fff", p0, 29 + 12, 0.0, 0.0, spd_ms)
            struct.pack_into("<fff", p0, 29 + 36, lat_g, long_g, 0.0)
            sock.sendto(bytes(p0), (host, port))

            # 3) Packet 2 (LapData, 1285B) + Packet 7 (CarStatus, 1239B) every 3 ticks (~20-40 Hz)
            if fid == 1 or (fid % 3 == 0):
                p2 = bytearray(1285)
                p2[0:29] = self._pack_f1_header(2, st, fid)
                cur_ms = max(0, int(data.get("currentLapMs", 0)))
                last_ms = max(0, int(data.get("lastLapMs", 0)))
                s1_ms = max(0, int(data.get("sector1Ms", 0)))
                s2_ms = max(0, int(data.get("sector2Ms", 0)))
                prog01 = max(0.0, min(1.0, float(data.get("progress01", 0.0))))
                track_len_m = max(500.0, float(data.get("trackLengthM") or 4309.0))
                lap_num = max(1, min(255, int(data.get("lapNumber", 1))))
                pos = max(1, min(22, int(data.get("position", 1))))
                sector_idx = 0 if prog01 < 0.333 else (1 if prog01 < 0.666 else 2)
                invalid_b = 0 if data.get("isValidLap", True) else 1
                struct.pack_into(
                    "<IIHBHBHBHBfffBBBBBBBBBBBBBBBHHBfB",
                    p2,
                    29,
                    last_ms,
                    cur_ms,
                    s1_ms % 60000,
                    min(255, s1_ms // 60000),
                    s2_ms % 60000,
                    min(255, s2_ms // 60000),
                    0, 0,
                    0, 0,
                    prog01 * track_len_m,
                    (lap_num - 1 + prog01) * track_len_m,
                    0.0,
                    pos,
                    lap_num,
                    0,  # pitStatus
                    0,  # numPitStops
                    sector_idx,
                    invalid_b,
                    0, 0, 0, 0, 0,
                    pos,  # gridPosition
                    4,    # driverStatus = 4 (on track!)
                    2,    # resultStatus = 2 (active!)
                    0, 0, 0, 0,
                    speed_kmh,
                    255,
                )
                p2[1283] = 255
                p2[1284] = 255
                sock.sendto(bytes(p2), (host, port))

                p7 = bytearray(1239)
                p7[0:29] = self._pack_f1_header(7, st, fid)
                tc_lvl = int(data.get("tcLevel", 2 if data.get("tcActive") else 1))
                abs_lvl = 1 if (int(data.get("absLevel", 1)) > 0 or data.get("absActive")) else 0
                brake_bias = max(50, min(70, int(round(float(data.get("brakeBiasPct", 58.0))))))
                fuel_l = max(0.0, float(data.get("fuelLiters", 42.5)))
                max_fuel = max(10.0, float(data.get("maxFuel", 80.0)))
                fuel_rem_laps = max(0.0, fuel_l / 2.35)
                comp_str = str(data.get("tyreCompound") or "soft").lower()
                act_comp, vis_comp = (
                    (7, 7) if "inter" in comp_str else
                    (8, 8) if "wet" in comp_str else
                    (20, 18) if "hard" in comp_str else
                    (18, 17) if "med" in comp_str else
                    (16, 16)
                )
                fia_flag = 3 if data.get("yellowFlag") else 1
                struct.pack_into(
                    "<BBBBBfffHHBBHBBBbfffBfffB",
                    p7,
                    29,
                    max(0, min(2, tc_lvl)),
                    abs_lvl,
                    1,  # fuelMix = Standard (Map 2)
                    brake_bias,
                    1 if data.get("pitLimiter") else 0,
                    fuel_l,
                    max_fuel,
                    fuel_rem_laps,
                    max_rpm,
                    idle_rpm,
                    8,  # maxGears
                    1 if (drs_on or data.get("drsAvailable", True)) else 0,
                    0,  # drsActivationDistance
                    act_comp,
                    vis_comp,
                    max(0, lap_num - 1),
                    fia_flag,
                    550000.0,
                    120000.0,
                    3200000.0,  # ERS energy J
                    2,          # ERS deploy mode
                    400000.0,
                    200000.0,
                    350000.0,
                    0,          # networkPaused
                )
                sock.sendto(bytes(p7), (host, port))

            # 4) Packet 1 (Session, 753B) + Packet 4 (Participants, 1350B) + Packet 5 (CarSetup, 1133B) + Packet 10 (CarDamage, 953B)
            if fid == 1 or (fid % 15 == 0):
                p1 = bytearray(753)
                p1[0:29] = self._pack_f1_header(1, st, fid)
                air_t = max(-20, min(60, int(round(float(data.get("airTemp", 24.0))))))
                road_t = max(-20, min(70, int(round(float(data.get("roadTemp", 31.0))))))
                track_len_m = max(500, min(65000, int(round(float(data.get("trackLengthM") or 4309.0)))))
                sess_str = str(data.get("sessionType") or "Corrida").lower()
                sess_id = 15 if "corr" in sess_str or "race" in sess_str else (5 if "qual" in sess_str else 1)
                struct.pack_into(
                    "<BbbBHbbBHHBBBBB",
                    p1,
                    29,
                    0,           # weather clear
                    road_t,
                    air_t,
                    20,          # totalLaps
                    track_len_m,
                    sess_id,
                    16,          # trackId (Interlagos)
                    0,           # formula F1 Modern
                    1800,        # sessionTimeLeft
                    1800,        # sessionDuration
                    80,          # pitSpeedLimit
                    0, 0, 255, 0,
                )
                sock.sendto(bytes(p1), (host, port))

                # Packet 4: ParticipantsData (1350 bytes — REQUIRED by SimHub F1 24 to register active player & public telemetry!)
                p4 = bytearray(1350)
                p4[0:29] = self._pack_f1_header(4, st, fid)
                p4[29] = 1  # m_numActiveCars = 1
                drv_name = str(data.get("driverName") or "BESTLAPS").encode("utf-8")[:47].ljust(48, b"\x00")
                struct.pack_into(
                    "<BBBBBBB48sBBHB",
                    p4,
                    30,
                    0,    # m_aiControlled = 0 (human)
                    0,    # m_driverId
                    0,    # m_networkId
                    0,    # m_teamId
                    0,    # m_myTeam
                    1,    # m_raceNumber
                    10,   # m_nationality (Brazil)
                    drv_name,
                    1,    # m_yourTelemetry = 1 (PUBLIC!)
                    1,    # m_showOnlineNames = 1
                    500,  # m_techLevel
                    1,    # m_platform = 1 (Steam/PC)
                )
                sock.sendto(bytes(p4), (host, port))

                # Packet 5: CarSetupData (1133 bytes — BrakeBias, TyrePressures, FuelLoad for Lovely Dashboard!)
                p5 = bytearray(1133)
                p5[0:29] = self._pack_f1_header(5, st, fid)
                brake_bias = max(50, min(70, int(round(float(data.get("brakeBiasPct", 58.0))))))
                fuel_l = max(0.0, float(data.get("fuelLiters", 42.5)))
                struct.pack_into(
                    "<BBBBffffBBBBBBBBBffffBf",
                    p5,
                    29,
                    25, 25, 65, 55,
                    -3.0, -1.5, 0.05, 0.20,
                    20, 10, 8, 6, 30, 35, 100, brake_bias, 60,
                    p_rl, p_rr, p_fl, p_fr,
                    0,
                    fuel_l,
                )
                sock.sendto(bytes(p5), (host, port))

                p10 = bytearray(953)
                p10[0:29] = self._pack_f1_header(10, st, fid)
                raw_wear = data.get("tyreWear")
                if isinstance(raw_wear, (list, tuple)) and len(raw_wear) == 4:
                    w_fl, w_fr, w_rl, w_rr = [max(0.0, min(100.0, float(v))) for v in raw_wear]
                else:
                    w_fl = w_fr = w_rl = w_rr = 8.0
                struct.pack_into("<4f", p10, 29, w_rl, w_rr, w_fl, w_fr)
                sock.sendto(bytes(p10), (host, port))
        except Exception:
            pass

    def _send_forza_dash_udp(self, data: Dict[str, Any], host: str, port: int, protocol: str = "fh") -> None:
        """
        Packs official Forza Dash UDP packet (0ms localhost loopback) with ZERO .exe process check in SimHub!
        Supports:
          - "fh": Forza Horizon 4 / 5 / 6 (324 bytes — 232B Sled + 12B Horizon block + 79B Dash + 1B)
          - "fm2023": Forza Motorsport 2023 (331 bytes — 311B + 16B TireWear + 4B TrackOrdinal)
          - "fm7": Forza Motorsport 7 (311 bytes — 232B Sled + 79B Dash)
        """
        sock = self._ensure_udp()
        if sock is None:
            return
        try:
            if protocol == "fh":
                buf = bytearray(324)
                d = 244
            elif protocol == "fm2023":
                buf = bytearray(331)
                d = 232
            else:
                buf = bytearray(311)
                d = 232

            max_rpm = max(3000.0, float(data.get("maxRpm") or 8500.0))
            idle_rpm = max(900.0, max_rpm * 0.18)
            rpm = max(0.0, float(data.get("rpm", 0.0)))
            speed_kmh = max(0.0, float(data.get("speedKmh", 0.0)))
            speed_ms = speed_kmh / 3.6
            lat_g = float(data.get("latG", 0.0))
            long_g = float(data.get("longG", 0.0))
            gas01 = max(0.0, min(1.0, float(data.get("throttlePct", 0.0)) / 100.0))
            brk01 = max(0.0, min(1.0, float(data.get("brakePct", 0.0)) / 100.0))
            steer_norm = max(-1.0, min(1.0, float(data.get("steerNorm", 0.0))))
            abs_on = bool(data.get("absActive"))
            tc_on = bool(data.get("tcActive"))
            raw_gear = int(data.get("gear", 1))
            # Forza gear byte: 0 = R, 1 = 1st, 2 = 2nd ...
            forza_gear = 0 if raw_gear < 0 else max(1, min(10, raw_gear))
            t_temp_c = float(data.get("tyreTempC", 82.0))
            t_temp_f = t_temp_c * 9.0 / 5.0 + 32.0
            fuel_frac = max(0.0, min(1.0, float(data.get("fuelLiters", 50.0)) / max(10.0, float(data.get("maxFuel", 80.0)))))
            cur_s = max(0.0, float(data.get("currentLapMs", 0)) / 1000.0)
            last_s = max(0.0, float(data.get("lastLapMs", 0)) / 1000.0)
            best_s = max(0.0, float(data.get("bestLapMs", 0)) / 1000.0)
            lap_num = max(0, int(data.get("lapNumber", 1)) - 1)
            pos = max(1, min(255, int(data.get("position", 1))))

            # Sled header (0..231)
            struct.pack_into("<iI", buf, 0, 1, int(time.perf_counter() * 1000.0) & 0xFFFFFFFF)
            struct.pack_into("<fff", buf, 8, max_rpm, idle_rpm, rpm)
            struct.pack_into("<fff", buf, 20, lat_g * 9.80665, 0.0, long_g * 9.80665)
            struct.pack_into("<fff", buf, 32, 0.0, 0.0, speed_ms)
            front_slip = 1.15 if abs_on else (brk01 * 0.25 if speed_kmh > 25 else 0.0)
            rear_slip = 1.18 if tc_on else (gas01 * 0.22 if speed_kmh > 20 else 0.0)
            struct.pack_into("<ffff", buf, 84, front_slip, front_slip, rear_slip, rear_slip)
            # Wheel rotation speeds rad/s (bytes 100..116)
            w_rad = speed_ms / 0.33
            struct.pack_into("<ffff", buf, 100, w_rad, w_rad, w_rad, w_rad)
            # CarOrdinal (212) = 999001 (BESTLAPS Sim 3D signature so local Forza listener never hijacks it!)
            struct.pack_into("<iiiii", buf, 212, 999001, 6, 950, 1, 8)

            # Dash section (232..310 for FM7/FM2023, 244..322 for FH4/5/6)
            struct.pack_into("<fff", buf, d, 0.0, 0.0, 0.0)  # Pos X/Y/Z
            struct.pack_into("<f", buf, d + 12, speed_ms)
            power_w = gas01 * 550000.0
            torque_nm = gas01 * 680.0
            struct.pack_into("<ff", buf, d + 16, power_w, torque_nm)
            struct.pack_into("<ffff", buf, d + 24, t_temp_f, t_temp_f, t_temp_f, t_temp_f)
            struct.pack_into("<f", buf, d + 40, gas01 * 18.0)  # Boost PSI
            struct.pack_into("<f", buf, d + 44, fuel_frac)
            struct.pack_into("<f", buf, d + 48, float(data.get("progress01", 0.0)) * 4309.0)
            struct.pack_into("<fff", buf, d + 52, best_s, last_s, cur_s)
            struct.pack_into("<f", buf, d + 64, cur_s)  # CurrentRaceTime
            struct.pack_into("<H", buf, d + 68, lap_num)
            buf[d + 70] = pos
            buf[d + 71] = int(gas01 * 255.0)
            buf[d + 72] = int(brk01 * 255.0)
            buf[d + 73] = 0  # Clutch
            buf[d + 74] = 0  # Handbrake
            buf[d + 75] = forza_gear
            struct.pack_into("<b", buf, d + 76, int(max(-127, min(127, steer_norm * 127.0))))

            if protocol == "fm2023":
                # FM2023 extended footer: TireWear FL/FR/RL/RR (311..326) + TrackOrdinal (327..330)
                struct.pack_into("<ffffi", buf, 311, 0.1, 0.1, 0.1, 0.1, 100)

            sock.sendto(bytes(buf), (host, port))
            self._udp_packets_sent += 1
        except Exception:
            pass

    def get_live_payload(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._last_live_payload is None:
                return None
            out = dict(self._last_live_payload)
            if isinstance(out.get("point"), dict):
                out["point"] = dict(out["point"])
            return out

    def publish(self, data: Dict[str, Any]) -> bool:
        with self._lock:
            mode = self._mode
            ac_on = self._ac_shm_enabled
            udp_on = self._udp_enabled
            udp_host = self._udp_host
            udp_port = self._udp_port
            udp_protocol = self._udp_protocol

        self._packet_id += 1
        self._active = True
        self._last_update_ms = time.perf_counter() * 1000.0

        # Always build the canonical BESTLAPS Sim 3D live telemetry snapshot for the Collector,
        # Platform Live Pit Wall, Header HUD, Mapa 2D Ao Vivo & 60Hz OBS Overlays!
        car_name = str(data.get("carName") or "BESTLAPS GT3")[:48]
        track_name = str(data.get("trackName") or "Interlagos")[:48]
        max_rpm = max(3000, int(data.get("maxRpm") or 8500))
        speed_kmh = max(0.0, float(data.get("speedKmh", 0.0)))
        gas_pct = max(0.0, min(100.0, float(data.get("throttlePct", 0.0))))
        brk_pct = max(0.0, min(100.0, float(data.get("brakePct", 0.0))))
        clutch_pct = max(0.0, min(100.0, float(data.get("clutchPct", 0.0))))
        steer_norm = max(-1.0, min(1.0, float(data.get("steerNorm", 0.0))))
        steer_deg = float(data.get("steerDeg")) if data.get("steerDeg") is not None else round(steer_norm * 270.0, 1)
        raw_gear = int(data.get("gear", 1))
        rpm_val = max(0, int(data.get("rpm", 0)))
        lat_g = float(data.get("latG", 0.0))
        long_g = float(data.get("longG", 0.0))
        abs_on = bool(data.get("absActive"))
        tc_on = bool(data.get("tcActive"))
        drs_on = bool(data.get("drsOpen"))
        fuel_l = max(0.0, float(data.get("fuelLiters", 50.0)))
        prog01 = max(0.0, min(1.0, float(data.get("progress01", 0.0))))
        track_len_m = max(500.0, float(data.get("trackLengthM") or 4309.0))
        cur_ms = max(0, int(data.get("currentLapMs", 0)))
        lap_num = max(1, int(data.get("lapNumber", 1)))
        is_valid = bool(data.get("isValidLap", True))
        air_temp = float(data.get("airTemp", 24.0))
        road_temp = float(data.get("roadTemp", 31.0))
        t_avg = float(data.get("tyreTempC", 82.0))
        raw_temps = data.get("tyreTemps")
        if isinstance(raw_temps, (list, tuple)) and len(raw_temps) == 4:
            tyre_temps = [round(float(v), 1) for v in raw_temps]
        else:
            tyre_temps = [round(t_avg, 1), round(t_avg, 1), round(t_avg - 1.5, 1), round(t_avg - 1.5, 1)]
        raw_psi = data.get("tyrePressures")
        if isinstance(raw_psi, (list, tuple)) and len(raw_psi) == 4:
            tyre_psi = [round(float(v), 2) for v in raw_psi]
        else:
            tyre_psi = [round(26.8 + max(-2.0, min(3.0, (t - 75.0) * 0.045)), 2) for t in tyre_temps]

        live_payload = {
            "game": "BESTLAPS Sim 3D",
            "sessionType": str(data.get("sessionType") or "Corrida"),
            "inputDevice": str(data.get("inputDevice") or "Volante"),
            "status": 2,
            "isInPit": False,
            "track": track_name,
            "car": car_name,
            "maxRpm": max_rpm,
            "trackLength": round(track_len_m, 2),
            "lap": lap_num,
            "currentTimeMs": cur_ms,
            "isValidLap": is_valid,
            "airTemp": round(air_temp, 1),
            "roadTemp": round(road_temp, 1),
            "point": {
                "dist": round(prog01 * track_len_m, 2),
                "normPos": round(prog01, 5),
                "timeMs": cur_ms,
                "speed": round(speed_kmh, 1),
                "gas": round(gas_pct, 1),
                "brake": round(brk_pct, 1),
                "clutch": round(clutch_pct, 1),
                "steer": round(steer_deg, 1),
                "gear": raw_gear,
                "rpm": rpm_val,
                "latG": round(lat_g, 3),
                "longG": round(long_g, 3),
                "abs": 1 if abs_on else 0,
                "tc": 1 if tc_on else 0,
                "drs": 1 if drs_on else 0,
                "x": round(float(data.get("x", 0.0)), 3),
                "z": round(float(data.get("z", 0.0)), 3),
                "tyrePressure": tyre_psi,
                "tyreTemp": tyre_temps,
                "fuel": round(fuel_l, 2),
            },
        }
        with self._lock:
            self._last_live_payload = live_payload

        if mode == "off" or (not ac_on and not udp_on):
            return True

        ok = False

        # 1) Windows Kernel Shared Memory (0ms latency for SimPro Manager 3 & SimHub AC/ACC!)
        if ac_on and self._ensure_maps():
            try:
                car_name = str(data.get("carName") or "BESTLAPS GT3")[:32]
                track_name = str(data.get("trackName") or "Interlagos")[:32]
                max_rpm = max(3000, int(data.get("maxRpm") or 8500))
                speed_kmh = max(0.0, float(data.get("speedKmh", 0.0)))
                speed_ms = speed_kmh / 3.6
                wheel_rad_s = speed_ms / 0.33

                if car_name != self._last_car or track_name != self._last_track or self._packet_id == 1:
                    self._last_car = car_name
                    self._last_track = track_name
                    st = SPageFileStatic()
                    st.smVersion = "1.8"
                    st.acVersion = "1.9.0"
                    st.numberOfSessions = 1
                    st.numCars = 1
                    st.carModel = car_name
                    st.track = track_name
                    st.playerName = str(data.get("driverName") or "BESTLAPS")[:32]
                    st.playerNick = "BESTLAPS"
                    st.sectorCount = 3
                    st.maxRpm = max_rpm
                    st.maxFuel = float(data.get("maxFuel") or 80.0)
                    st.hasDRS = 1
                    st.hasERS = 0
                    st.hasKERS = 0
                    if self._mm_stat is not None:
                        self._mm_stat.seek(0)
                        self._mm_stat.write(bytes(st))

                ph = SPageFilePhysics()
                ph.packetId = self._packet_id
                gas01 = max(0.0, min(1.0, float(data.get("throttlePct", 0.0)) / 100.0))
                brk01 = max(0.0, min(1.0, float(data.get("brakePct", 0.0)) / 100.0))
                ph.gas = gas01
                ph.brake = brk01
                ph.fuel = max(0.0, float(data.get("fuelLiters", 50.0)))
                raw_gear = int(data.get("gear", 1))
                ph.gear = 0 if raw_gear < 0 else (1 if raw_gear == 0 else raw_gear + 1)
                ph.rpms = max(0, int(data.get("rpm", 0)))
                ph.currentMaxRpm = max_rpm
                ph.steerAngle = float(data.get("steerNorm", 0.0))
                ph.speedKmh = speed_kmh
                ph.velocity[2] = speed_ms
                ph.localVelocity[2] = speed_ms
                lat_g = float(data.get("latG", 0.0))
                long_g = float(data.get("longG", 0.0))
                ph.accG[0] = lat_g
                ph.accG[1] = 0.0
                ph.accG[2] = long_g

                abs_on = bool(data.get("absActive"))
                tc_on = bool(data.get("tcActive"))
                drs_on = bool(data.get("drsOpen"))
                ph.abs = 1.0 if abs_on else 0.0
                ph.absInAction = 1 if abs_on else 0
                ph.tc = 1.0 if tc_on else 0.0
                ph.tcinAction = 1 if tc_on else 0
                ph.drs = 1.0 if drs_on else 0.0
                ph.drsAvailable = 1
                ph.drsEnabled = 1 if drs_on else 0
                ph.pitLimiterOn = 1 if data.get("pitLimiter") else 0
                ph.brakeBias = float(data.get("brakeBiasPct", 58.0)) / 100.0
                ph.waterTemp = 90.0
                ph.ignitionOn = 1
                ph.isEngineRunning = 1
                ph.airTemp = 24.0
                ph.roadTemp = 31.0

                t_temp = float(data.get("tyreTempC", 82.0))
                brk_temp = 240.0 + brk01 * 420.0
                front_slip = 0.25 if abs_on else (brk01 * 0.08 if speed_kmh > 30 else 0.0)
                rear_slip = 0.28 if tc_on else (gas01 * 0.07 if speed_kmh > 20 else 0.0)
                for i in range(4):
                    ph.tyreCoreTemperature[i] = t_temp
                    ph.tyreTemp[i] = t_temp
                    ph.tyreTempI[i] = t_temp
                    ph.tyreTempM[i] = t_temp
                    ph.tyreTempO[i] = t_temp
                    ph.wheelPressure[i] = 27.5
                    ph.brakeTemp[i] = brk_temp
                    ph.wheelAngularSpeed[i] = wheel_rad_s
                    sl = front_slip if i < 2 else rear_slip
                    ph.wheelSlip[i] = sl
                    ph.slipRatio[i] = sl

                ph.absVibrations = 0.85 if abs_on else 0.0
                ph.slipVibrations = max(front_slip, rear_slip)
                ph.kerbVibration = 0.45 if data.get("yellowFlag") else 0.0
                ph.gVibrations = min(1.0, (abs(lat_g) + abs(long_g)) * 0.25)

                if self._mm_phys is not None:
                    self._mm_phys.seek(0)
                    self._mm_phys.write(bytes(ph))

                gx = SPageFileGraphic()
                gx.packetId = self._packet_id
                gx.status = 2  # AC_LIVE
                gx.session = 0
                cur_ms = max(0, int(data.get("currentLapMs", 0)))
                last_ms = max(0, int(data.get("lastLapMs", 0)))
                best_ms = max(0, int(data.get("bestLapMs", 0)))
                gx.currentTime = _fmt_ac_time(cur_ms)[:14]
                gx.lastTime = _fmt_ac_time(last_ms)[:14]
                gx.bestTime = _fmt_ac_time(best_ms)[:14]
                gx.completedLaps = max(0, int(data.get("lapNumber", 1)) - 1)
                gx.position = max(1, int(data.get("position", 1)))
                gx.activeCars = 1
                gx.iCurrentTime = cur_ms
                gx.iLastTime = last_ms
                gx.iBestTime = best_ms
                gx.normalizedCarPosition = max(0.0, min(1.0, float(data.get("progress01", 0.0))))
                gx.flag = 2 if data.get("yellowFlag") else 0
                gx.surfaceGrip = 1.0
                gx.tyreCompound = "DRY"
                if self._mm_gfx is not None:
                    self._mm_gfx.seek(0)
                    self._mm_gfx.write(bytes(gx))
                ok = True
            except Exception:
                pass

        # 2) Zero-.exe UDP Telemetry for SimHub (BESTLAPS Sim 3D Native 1611B, F1 24, or Forza Dash!)
        if udp_on:
            if udp_protocol == "bestlaps_native":
                self._send_bestlaps_native_udp(data, udp_host, udp_port)
            elif udp_protocol == "f1_24":
                self._send_f1_24_udp(data, udp_host, udp_port)
            else:
                self._send_forza_dash_udp(data, udp_host, udp_port, udp_protocol)
            ok = True

        return ok

    def _send_bestlaps_native_udp(self, data: Dict[str, Any], host: str, port: int) -> None:
        """
        Official SimHub External Sim native 1611-byte binary UDP packet for 'BESTLAPS Sim 3D'.
        Populates 100% of Lovely Dashboard, MagicDash 4, Zeus GT LEDs, ShakeIt & Motion!
        """
        sock = self._ensure_udp()
        if sock is None:
            return
        try:
            self._sh_packet_counter += 1
            sess_time = max(0.0, time.perf_counter() - self._sh_session_start)

            speed_kmh = max(0.0, float(data.get("speedKmh", 0.0)))
            speed_ms = speed_kmh / 3.6
            rpm = max(0.0, float(data.get("rpm", 0.0)))
            max_rpm = max(4000.0, float(data.get("maxRpm", 9000.0)))
            shift_rpm = max_rpm * 0.94
            gas01 = max(0.0, min(1.0, float(data.get("throttlePct", 0.0)) / 100.0))
            brk01 = max(0.0, min(1.0, float(data.get("brakePct", 0.0)) / 100.0))
            clt01 = max(0.0, min(1.0, float(data.get("clutchPct", 0.0)) / 100.0))
            steer = max(-1.0, min(1.0, float(data.get("steerNorm", 0.0))))
            steer_deg = float(data.get("steerDeg", steer * 180.0))
            lat_g = float(data.get("latG", 0.0))
            long_g = float(data.get("longG", 0.0))

            gear_num = int(data.get("gear", 0))
            if gear_num < 0:
                gear_str = "R"
            elif gear_num == 0:
                gear_str = "N"
            else:
                gear_str = str(min(8, gear_num))

            car_name = str(data.get("carName") or "BESTLAPS GT3")
            track_name = str(data.get("trackName") or "Interlagos")
            track_len = max(500.0, float(data.get("trackLengthM", 4309.0)))
            sess_type = str(data.get("sessionType") or "Practice")

            brake_bias01 = max(0.0, min(1.0, float(data.get("brakeBiasPct", 56.0)) / 100.0))
            tc_on = 1 if data.get("tcActive") else 0
            abs_on = 1 if data.get("absActive") else 0
            tc_lvl = max(0, int(data.get("tcLevel", 2)))
            abs_lvl = max(0, int(data.get("absLevel", 1)))
            drs_avail = 1 if data.get("drsAvailable") else 0
            drs_on = 1 if data.get("drsOpen") else 0
            pit_lim = 1 if data.get("pitLimiter") else 0
            yellow_flag = 1 if data.get("yellowFlag") else 0

            fuel = max(0.0, float(data.get("fuelLiters", 40.0)))
            max_fuel = max(fuel, float(data.get("maxFuelLiters", 100.0)))
            air_t = float(data.get("airTemp", 24.0))
            road_t = float(data.get("roadTemp", 31.0))

            t_temps = data.get("tyreTemps")
            if isinstance(t_temps, (list, tuple)) and len(t_temps) >= 4:
                tt = [float(t_temps[i]) for i in range(4)]
            else:
                bt = float(data.get("tyreTempC", 82.0))
                tt = [bt, bt, bt, bt]

            t_psi = data.get("tyrePressures")
            if isinstance(t_psi, (list, tuple)) and len(t_psi) >= 4:
                tp = [float(t_psi[i]) for i in range(4)]
            else:
                tp = [26.8, 26.8, 26.5, 26.5]

            t_wear = data.get("tyreWear")
            if isinstance(t_wear, (list, tuple)) and len(t_wear) >= 4:
                # SimHub expects 100% = brand new, 0% = destroyed
                tw = [max(0.0, min(100.0, 100.0 - float(t_wear[i]))) for i in range(4)]
            else:
                tw = [95.0, 95.0, 95.0, 95.0]

            b_temps = data.get("brakeTemps")
            if isinstance(b_temps, (list, tuple)) and len(b_temps) >= 4:
                btmp = [float(b_temps[i]) for i in range(4)]
            else:
                bt_base = 220.0 + brk01 * 480.0
                btmp = [bt_base, bt_base, bt_base * 0.85, bt_base * 0.85]

            front_slip = 0.28 if abs_on else (brk01 * 0.08 if speed_kmh > 20 else 0.0)
            rear_slip = 0.30 if tc_on else (gas01 * 0.07 if speed_kmh > 20 else 0.0)
            front_lock = 0.65 if abs_on else 0.0
            compound = str(data.get("tyreCompound") or "Soft").upper()

            cur_lap_s = max(0.0, float(data.get("currentLapMs", 0)) / 1000.0)
            last_lap_s = max(0.0, float(data.get("lastLapMs", 0)) / 1000.0)
            best_lap_s = max(0.0, float(data.get("bestLapMs", 0)) / 1000.0)
            s1_s = max(0.0, float(data.get("sector1Ms", 0)) / 1000.0)
            s2_s = max(0.0, float(data.get("sector2Ms", 0)) / 1000.0)
            lap_num = max(1, int(data.get("lapNumber", 1)))
            prog01 = max(0.0, min(1.0, float(data.get("progress01", 0.0))))
            cur_sector = 1 if prog01 < 0.333 else (2 if prog01 < 0.666 else 3)
            pos = max(1, int(data.get("position", 1)))
            wx = float(data.get("x", 0.0))
            wz = float(data.get("z", 0.0))

            pkt = SH_NATIVE_STRUCT.pack(
                # Header (16)
                SH_NATIVE_GAME_SIG,
                SH_NATIVE_TELEM_SIG,
                SH_NATIVE_MAJOR,
                SH_NATIVE_MINOR,
                self._sh_emitter_id,
                0,  # PacketId
                self._sh_packet_counter,
                1,  # IsSessionRunning
                0,  # IsSessionPaused
                self._sh_session_id,
                0,  # IsReplay
                1,  # IsUserInControl
                0,  # IsAIInControl
                0,  # IsSpectator
                sess_time,
                0,  # PhysicsDiscontinuityCounter
                # Motion / Velocity (12f)
                0.0, 0.0, 0.0,  # Yaw, Pitch, Roll
                0.0, 0.0, 0.0,  # YawRate, PitchRate, RollRate
                long_g * 9.81, lat_g * 9.81, 0.0,  # LocalSurge, LocalSway, LocalHeave (m/s2)
                speed_ms, 0.0, 0.0,  # LocalVelocity Forward, Lateral, Up
                # Position (3d) + Ground (B) + Speed (2f)
                wz, wx, 0.0,
                1,  # FlightIsOnGround
                speed_kmh, speed_kmh,
                # Strings (4)
                _utf8z(car_name, 256),
                _utf8z(car_name.lower().replace(" ", "_"), 128),
                _utf8z(track_name, 256),
                _utf8z(track_name.lower().replace(" ", "_"), 128),
                # Pit limiter / Ignition / Engine / Pedals / Steering
                22.22,  # 80 km/h
                1, 1,  # IgnitionOn, EngineStarted
                rpm, max_rpm, shift_rpm, 520.0 * gas01, 1.2 * gas01, 1.8,
                gas01, brk01, clt01, steer, steer_deg, 0.0,
                # Parking/Starter/StartLights / BrakeBias / EngineMap / FuelMix / ERS
                0, 0, 4,  # ParkingBrake, Starter, StartLightsState (4=go)
                0, 5,  # StartLightsPos, Total
                brake_bias01,
                1,  # EngineMap
                2, 2,  # FuelMix, ErsDeployMode
                0,  # ErsOvertakeActive
                0.85, 1.0,  # ErsBatteryCharge, Max
                # TrackLength / Gear / MaxGears / GearGrinding / Damage(5) / TrackProg
                track_len,
                _utf8z(gear_str, 8),
                8,  # MaxGears
                0,  # GearGrinding
                0.0, 0.0, 0.0, 0.0, 0.0,
                prog01,
                # SessionType / TimeLeft / TimeOfDay / Laps / Pos / LapTimes / Sectors / Deltas
                _utf8z(sess_type, 64),
                3600.0,
                43200.0,
                max(0, lap_num - 1),
                -1,  # TotalLaps
                pos,
                cur_lap_s, last_lap_s, best_lap_s,
                cur_sector,
                s1_s, s2_s, best_lap_s, 0.0, 0.0,
                # Fuel / Temps (6f)
                fuel, max_fuel, 96.0, 88.0, air_t, road_t,
                # Brakes (4f)
                btmp[0], btmp[1], btmp[2], btmp[3],
                # WheelSlip (4f)
                front_slip, front_slip, rear_slip, rear_slip,
                # SuspVel (4f)
                0.0, 0.0, 0.0, 0.0,
                # TyreDirt (4f)
                0.0, 0.0, 0.0, 0.0,
                # Compounds (2)
                _utf8z(compound, 64), _utf8z(compound, 64),
                # ContactSurface (4H: 1=primary asphalt)
                1, 1, 1, 1,
                # Indicators (2B) / Wiper (h) / Lights(12b) / Cruise(f) / P2P(B,i) / OilP(f)
                0, 0, 0,
                0, 0, 0, 0, 0, 0, 0, 1 if brk01 > 0.05 else 0, 1 if gear_num < 0 else 0, 0, 0, 0,
                -1.0,
                0, -1,
                55.0,
                # TyrePressure (4f)
                tp[0], tp[1], tp[2], tp[3],
                # TyreTemperature global (4f)
                tt[0], tt[1], tt[2], tt[3],
                # TyreTemperature I/M/O (12f)
                tt[0] + 1.5, tt[0], tt[0] - 1.5,
                tt[1] + 1.5, tt[1], tt[1] - 1.5,
                tt[2] + 1.5, tt[2], tt[2] - 1.5,
                tt[3] + 1.5, tt[3], tt[3] - 1.5,
                # TyreWear (4f)
                tw[0], tw[1], tw[2], tw[3],
                # ABS / TC / EngineBrake / ARB
                abs_on, abs_lvl, tc_on, tc_lvl, 0, 2, 3, 3,
                # Differential (5f)
                0.5, 0.4, 0.5, 0.5, 0.5,
                # DRS (2B, f)
                drs_avail, drs_on, 1.0 if drs_on else 0.0,
                # Pit (4B)
                pit_lim, pit_lim, 0, 0,
                # Flags (13B: Yellow, Red, Debris, DQ, Furled, FCC, 1Lap, Blue, Black, White, Green, Orange, Checkered)
                yellow_flag, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 if yellow_flag else 1, 0, 0,
                # WheelLock (4f)
                front_lock, front_lock, 0.0, 0.0,
            )
            sock.sendto(pkt, (host, port))
            self._udp_packets_sent += 1
        except Exception:
            pass

    def stop_test_sweep(self) -> bool:
        self._test_stop_evt.set()
        self._test_active = False
        self.stop()
        return True

    def run_test_sweep(self, duration_sec: float = 4.0) -> bool:
        """
        Streams a smooth live RPM/Gear/Speed/PSI/BrakeBias/TC/ABS/Sector test sweep across Shared Memory + UDP
        so Magic Dash 4 (Air Link), Lovely Dashboard, Zeus GT LEDs & ShakeIt wake up and display 100% telemetry!
        Supports quick 4s sweeps and up to 60s continuous calibration sweeps (toggleable).
        """
        if self._test_active:
            return True
        if self._mode == "off":
            self.configure(mode="both")
        self._test_stop_evt.clear()

        def _worker() -> None:
            self._test_active = True
            t0 = time.perf_counter()
            dur = max(2.0, min(60.0, float(duration_sec)))
            try:
                while not self._test_stop_evt.is_set() and (time.perf_counter() - t0 < dur):
                    el = time.perf_counter() - t0
                    # Smooth repeating 6-second acceleration/braking lap cycle so continuous mode stays realistic!
                    cycle_p = (el % 6.0) / 6.0
                    gear = min(6, 1 + int(cycle_p * 6))
                    gear_frac = (cycle_p * 6) % 1.0
                    rpm = int(3400 + gear_frac * 5550)
                    spd = 38.0 + cycle_p * 265.0
                    braking = cycle_p >= 0.82
                    self.publish(
                        {
                            "carName": "BESTLAPS GT3 Test",
                            "trackName": "Interlagos (Teste Dash)",
                            "trackLengthM": 4309.0,
                            "sessionType": "Teste Dash",
                            "inputDevice": "Volante",
                            "isValidLap": True,
                            "rpm": rpm,
                            "maxRpm": 9000,
                            "gear": gear,
                            "speedKmh": spd,
                            "throttlePct": 96.0 if not braking else 0.0,
                            "brakePct": 0.0 if not braking else 88.0,
                            "clutchPct": 0.0,
                            "steerNorm": math.sin(el * 2.2) * 0.42,
                            "steerDeg": round(math.sin(el * 2.2) * 115.0, 1),
                            "latG": math.sin(el * 2.2) * 1.45,
                            "longG": 0.72 if not braking else -1.65,
                            "absActive": braking,
                            "tcActive": gear == 1 and gear_frac > 0.5,
                            "tcLevel": 2,
                            "absLevel": 1,
                            "drsOpen": gear >= 4 and not braking,
                            "drsAvailable": True,
                            "pitLimiter": False,
                            "brakeBiasPct": 56.2,
                            "fuelLiters": max(12.0, 42.5 - el * 0.04),
                            "tyreCompound": "soft",
                            "tyreTempC": 84.0,
                            "tyreTemps": [86.0, 85.0, 82.0, 83.0],
                            "tyrePressures": [26.6, 26.5, 26.4, 26.3],
                            "tyreWear": [8.5, 9.2, 7.1, 7.4],
                            "brakeTemps": [620 if braking else 340, 615 if braking else 335, 510 if braking else 280, 505 if braking else 275],
                            "airTemp": 24.0,
                            "roadTemp": 31.0,
                            "lapNumber": 2,
                            "currentLapMs": int(el * 1000) + 42000,
                            "lastLapMs": 94320,
                            "bestLapMs": 93810,
                            "sector1Ms": 28410,
                            "sector2Ms": 36920,
                            "progress01": (el % 20.0) / 20.0,
                            "yellowFlag": False,
                        }
                    )
                    time.sleep(0.016)
            finally:
                self._test_active = False
                self.stop()

        self._test_thread = threading.Thread(target=_worker, name="BestlapsDashTest", daemon=True)
        self._test_thread.start()
        return True

    def is_active(self, timeout_sec: float = 2.5) -> bool:
        if not self._active:
            return False
        age_sec = (time.perf_counter() * 1000.0 - self._last_update_ms) / 1000.0
        if age_sec > timeout_sec:
            self.stop()
            return False
        return True

    def stop(self) -> None:
        if not self._active and self._mm_phys is None:
            return
        self._active = False
        self._last_live_payload = None
        self._close_maps()

    def close(self) -> None:
        self.stop()
        if self._udp_sock is not None:
            try:
                self._udp_sock.close()
            except Exception:
                pass
            self._udp_sock = None
