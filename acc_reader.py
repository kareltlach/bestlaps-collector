"""
Windows Shared Memory reader for Assetto Corsa Competizione (ACC).
Uses Win32 OpenFileMappingW(FILE_MAP_READ) so it ONLY opens existing mappings
created by ACC and NEVER creates/locks Local\\acpmf_* before ACC launches.
"""

import ctypes
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Optional

from ac_evo_reader import ACEVOSharedMemoryReader
from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic
from ams2_reader import AMS2SharedMemoryReader
from beamng_reader import BeamNGUDPReader
from dirt_rally_reader import DiRTRallyUDPReader
from ea_wrc_reader import EAWRCUDPReader
from f1_reader import F1UDPReader
from forza_reader import ForzaUDPReader
from gt7_reader import GT7UDPReader
from iracing_reader import iRacingSharedMemoryReader
from kartkraft_reader import KartKraftUDPReader
from lmu_reader import LMUSharedMemoryReader
from raceroom_reader import RaceRoomSharedMemoryReader
from rbr_reader import RBRUDPReader
from rfactor2_reader import RFactor2SharedMemoryReader

FILE_MAP_READ = 0x0004

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenFileMappingW.restype = wintypes.HANDLE

kernel32.MapViewOfFile.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_size_t,
]
kernel32.MapViewOfFile.restype = ctypes.c_void_p

kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
kernel32.UnmapViewOfFile.restype = wintypes.BOOL

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


@dataclass
class ACCSnapshot:
    physics: SPageFilePhysics
    graphics: SPageFileGraphic
    static: SPageFileStatic
    native_incident_count: Optional[int] = None
    nearest_opponent_id: Optional[str] = None
    nearest_opponent_distance_m: Optional[float] = None
    native_collision_flag: bool = False
    is_duplicate_frame: bool = False
    hd_subsamples: Optional[list] = None


class _BestLapsHd400Header(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("Magic", ctypes.c_uint32),
        ("Version", ctypes.c_uint32),
        ("SampleRateHz", ctypes.c_uint32),
        ("Capacity", ctypes.c_uint32),
        ("SampleStrideBytes", ctypes.c_uint32),
        ("WriteSeq", ctypes.c_uint32),
        ("LapNumber", ctypes.c_uint32),
        ("SessionStatus", ctypes.c_uint32),
        ("TrackLengthM", ctypes.c_float),
        ("Reserved", ctypes.c_uint32 * 7),
    ]


class _BestLapsHd400Sample(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("Seq", ctypes.c_uint32),
        ("LapTimeMs", ctypes.c_int32),
        ("DistM", ctypes.c_float),
        ("NormPos", ctypes.c_float),
        ("PosX", ctypes.c_float),
        ("PosZ", ctypes.c_float),
        ("SpeedKmh", ctypes.c_float),
        ("GasPct", ctypes.c_float),
        ("BrakePct", ctypes.c_float),
        ("ClutchPct", ctypes.c_float),
        ("SteerDeg", ctypes.c_float),
        ("Gear", ctypes.c_int32),
        ("Rpm", ctypes.c_float),
        ("LatG", ctypes.c_float),
        ("LongG", ctypes.c_float),
        ("VertG", ctypes.c_float),
        ("YawRateDegS", ctypes.c_float),
        ("PitchDeg", ctypes.c_float),
        ("RollDeg", ctypes.c_float),
        ("SuspTravelMm", ctypes.c_float * 4),
        ("SuspVelMmS", ctypes.c_float * 4),
        ("RideHeightMm", ctypes.c_float * 2),
        ("WheelSlip", ctypes.c_float * 4),
        ("SuspLoadN", ctypes.c_float * 4),
        ("TyreTempSurf", ctypes.c_float * 4),
        ("TyreTempCore", ctypes.c_float * 4),
        ("BrakeTempC", ctypes.c_float * 4),
        ("FinalFfbNorm", ctypes.c_float),
        ("FuelLiters", ctypes.c_float),
        ("AbsActive", ctypes.c_uint8),
        ("TcActive", ctypes.c_uint8),
        ("DrsOpen", ctypes.c_uint8),
        ("SurfaceType", ctypes.c_uint8),
    ]


class _BestLapsHd400Ring(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("Header", _BestLapsHd400Header),
        ("Samples", _BestLapsHd400Sample * 256),
    ]


assert ctypes.sizeof(_BestLapsHd400Header) == 64
assert ctypes.sizeof(_BestLapsHd400Sample) == 208
assert ctypes.sizeof(_BestLapsHd400Ring) == 53312


class _BestLapsEvo400HzRingReader:
    """Lock-free reader for BESTLAPS Evo's 400 Hz physics substep ring buffer (Local\\bestlaps_evo_hd_400hz)."""

    MAP_NAME = "Local\\bestlaps_evo_hd_400hz"
    MAGIC = 0x424C3430

    def __init__(self) -> None:
        self._mem = _Win32SharedMem(self.MAP_NAME, ctypes.sizeof(_BestLapsHd400Ring))
        self._last_seq: int = 0

    def close(self) -> None:
        self._mem.close()
        self._last_seq = 0

    def drain_samples(self) -> list:
        if not self._mem.view and not self._mem.open():
            return []
        try:
            ring = self._mem.read_struct(_BestLapsHd400Ring)
            if ring is None or ring.Header.Magic != self.MAGIC:
                return []
            if ring.Header.SessionStatus != 2:
                return []
            write_seq = int(ring.Header.WriteSeq)
            if write_seq == 0 or write_seq == self._last_seq:
                return []
            cap = int(ring.Header.Capacity) or 256
            if self._last_seq == 0 or write_seq < self._last_seq or (write_seq - self._last_seq) > (cap - 4):
                # First connect or wrap-around: take recent batch cleanly
                start_seq = max(1, write_seq - min(16, cap - 4))
            else:
                start_seq = self._last_seq + 1

            out = []
            mask = cap - 1
            for seq in range(start_seq, write_seq + 1):
                s = ring.Samples[seq & mask]
                if int(s.Seq) != seq:
                    continue
                out.append({
                    "dist": round(float(s.DistM), 3),
                    "normPos": round(float(s.NormPos), 6),
                    "timeMs": int(s.LapTimeMs),
                    "speed": round(float(s.SpeedKmh), 1),
                    "gas": round(float(s.GasPct), 1),
                    "brake": round(float(s.BrakePct), 1),
                    "clutch": round(float(s.ClutchPct), 1),
                    "steer": round(float(s.SteerDeg), 2),
                    "gear": int(s.Gear),
                    "rpm": int(round(float(s.Rpm))),
                    "latG": round(float(s.LatG), 3),
                    "longG": round(float(s.LongG), 3),
                    "vertG": round(float(s.VertG), 3),
                    "yawRateDegS": round(float(s.YawRateDegS), 2),
                    "pitch": round(float(s.PitchDeg), 2),
                    "roll": round(float(s.RollDeg), 2),
                    "x": round(float(s.PosX), 3),
                    "z": round(float(s.PosZ), 3),
                    "suspTravel": [round(float(s.SuspTravelMm[i]), 2) for i in range(4)],
                    "suspVel": [round(float(s.SuspVelMmS[i]), 1) for i in range(4)],
                    "rideHeight": [round(float(s.RideHeightMm[0]), 2), round(float(s.RideHeightMm[1]), 2)],
                    "wheelSlip": [round(float(s.WheelSlip[i]), 3) for i in range(4)],
                    "wheelLoad": [round(float(s.SuspLoadN[i]), 1) for i in range(4)],
                    "tyreTempSurf": [round(float(s.TyreTempSurf[i]), 1) for i in range(4)],
                    "tyreTempCore": [round(float(s.TyreTempCore[i]), 1) for i in range(4)],
                    "brakeTemp": [round(float(s.BrakeTempC[i]), 1) for i in range(4)],
                    "finalFF": round(float(s.FinalFfbNorm), 4),
                    "fuel": round(float(s.FuelLiters), 3),
                    "abs": int(s.AbsActive),
                    "tc": int(s.TcActive),
                    "drs": int(s.DrsOpen),
                    "surface": int(s.SurfaceType),
                })
            self._last_seq = write_seq
            return out
        except Exception:
            self.close()
            return []


class _Win32SharedMem:
    def __init__(self, name: str, size: int) -> None:
        self.name = name
        self.size = size
        self.handle: Optional[int] = None
        self.view: Optional[int] = None

    def open(self) -> bool:
        handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, self.name)
        if not handle:
            return False
        view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, self.size)
        if not view:
            kernel32.CloseHandle(handle)
            return False
        self.handle = handle
        self.view = view
        return True

    def read_struct(self, struct_cls):
        if not self.view:
            return None
        buf = (ctypes.c_char * self.size).from_address(self.view)
        return struct_cls.from_buffer_copy(buf)

    def close(self) -> None:
        if self.view:
            kernel32.UnmapViewOfFile(self.view)
            self.view = None
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None


class ACCSharedMemoryReader:
    PHYSICS_MAP = "Local\\acpmf_physics"
    GRAPHICS_MAP = "Local\\acpmf_graphics"
    STATIC_MAP = "Local\\acpmf_static"

    def __init__(self) -> None:
        self._physics = _Win32SharedMem(self.PHYSICS_MAP, ctypes.sizeof(SPageFilePhysics))
        self._graphics = _Win32SharedMem(self.GRAPHICS_MAP, ctypes.sizeof(SPageFileGraphic))
        self._static = _Win32SharedMem(self.STATIC_MAP, ctypes.sizeof(SPageFileStatic))
        self._evo_hd400 = _BestLapsEvo400HzRingReader()
        self._ac_evo = ACEVOSharedMemoryReader()
        self._rf2 = RFactor2SharedMemoryReader()
        self._lmu = LMUSharedMemoryReader()
        self._iracing = iRacingSharedMemoryReader()
        self._ams2 = AMS2SharedMemoryReader()
        self._raceroom = RaceRoomSharedMemoryReader()
        self._gt7 = GT7UDPReader()
        self._forza = ForzaUDPReader()
        self._f1 = F1UDPReader()
        self._dirt = DiRTRallyUDPReader()
        self._ea_wrc = EAWRCUDPReader()
        self._beamng = BeamNGUDPReader()
        self._kartkraft = KartKraftUDPReader()
        self._rbr = RBRUDPReader()
        self._alt_readers = (
            self._ac_evo,
            self._rf2,   # Must precede _lmu so rFactor 2 is never hijacked by LMU ($rFactor2SMMP_Telemetry$)
            self._lmu,
            self._iracing,
            self._ams2,
            self._raceroom,
            self._gt7,
            self._forza,
            self._f1,
            self._dirt,
            self._ea_wrc,
            self._beamng,
            self._kartkraft,
            self._rbr,
        )
        # Map each alt-reader instance to its PC executable names so menus/loading screens NEVER flicker disconnect
        self._alt_reader_exes = {
            self._ac_evo: ("assettocorsaevo.exe", "acevo.exe"),
            self._rf2: ("rfactor2.exe", "rfactor2 dedicated.exe"),
            self._lmu: ("le mans ultimate.exe", "lemansultimate.exe"),
            self._iracing: ("iracingsim64dx11.exe", "iracingsim64.exe"),
            self._ams2: ("ams2avx.exe", "ams2.exe"),
            self._raceroom: ("rrre.exe", "rrre64.exe"),
            self._gt7: (),  # PlayStation LAN UDP (no local Windows exe)
            self._forza: (
                "forza_gaming.desktop.x64_release_final.exe",
                "forzamotorsport.exe",
                "forzahorizon5.exe",
                "forzahorizon6.exe",
                "forzahorizon4.exe",
            ),
            self._f1: ("f1_24.exe", "f1_25.exe", "f1_23.exe", "f1_26.exe"),
            self._dirt: ("drt.exe", "dirtrally.exe", "dirtrally2.exe", "dirtrally2_0.exe"),
            self._ea_wrc: ("wrc.exe", "easportswrc.exe"),
            self._beamng: ("beamng.drive.exe", "beamng.drive.x64.exe", "beamng.drive.x64.ui.exe"),
            self._kartkraft: ("kartkraft.exe", "kartkraft-win64-shipping.exe"),
            self._rbr: ("richardburnsrally_sse.exe", "richardburnsrally.exe", "rbr_sse.exe"),
        }
        self._active_alt_reader = None
        self._last_alt_snap: Optional[ACCSnapshot] = None
        self._alt_miss_ticks: int = 0
        self._alt_last_seen_ts: float = 0.0
        self._alt_last_probe_ts: float = 0.0
        self._alt_last_proc_check_ts: float = 0.0
        self._alt_proc_alive: bool = False
        self._connected: bool = False
        self._last_packet_id: int = -1
        self._stale_ticks: int = 0
        self._last_fresh_ts: float = 0.0
        self._last_alt_probe_ts: float = 0.0
        self._last_shm_alive_probe_ts: float = 0.0
        self._last_evo_udp_drain_ts: float = 0.0
        self._acr_checked_once: bool = False
        self._is_ac_rally: bool = False

    @staticmethod
    def _any_process_running(exe_names: tuple) -> bool:
        if not exe_names:
            return False
        targets = frozenset(exe_names)
        try:
            TH32CS_SNAPPROCESS = 0x00000002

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
            snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
            if not snap or snap == wintypes.HANDLE(-1).value:
                return False
            try:
                pe = _PE32W()
                pe.dwSize = ctypes.sizeof(_PE32W)
                if k32.Process32FirstW(snap, ctypes.byref(pe)):
                    while True:
                        if pe.szExeFile.lower() in targets:
                            return True
                        if not k32.Process32NextW(snap, ctypes.byref(pe)):
                            break
            finally:
                k32.CloseHandle(snap)
        except Exception:
            pass
        return False

    @classmethod
    def _is_acr_process_running(cls) -> bool:
        return cls._any_process_running(
            (
                "acr.exe",
                "acrally.exe",
                "assettocorsarally.exe",
                "acr-win64-shipping.exe",
                "assettocorsarally-win64-shipping.exe",
            )
        )

    @staticmethod
    def _make_held_snapshot(snap: ACCSnapshot, mark_off: bool = False) -> ACCSnapshot:
        """Return a stable duplicate/held snapshot so menus, pauses & loading screens NEVER flicker."""
        gfx = snap.graphics
        if mark_off:
            try:
                gfx = SPageFileGraphic.from_buffer_copy(snap.graphics)
                gfx.status = 0
                gfx.isInPit = 0
            except Exception:
                pass
        return ACCSnapshot(
            physics=snap.physics,
            graphics=gfx,
            static=snap.static,
            native_incident_count=snap.native_incident_count,
            nearest_opponent_id=snap.nearest_opponent_id,
            nearest_opponent_distance_m=snap.nearest_opponent_distance_m,
            native_collision_flag=False,
            is_duplicate_frame=True,
            hd_subsamples=None,
        )

    def _probe_shm_still_owned(self) -> bool:
        """
        Atomically release our Local\\acpmf_* handles and immediately attempt to reopen.
        Because Windows destroys a named kernel Section the instant its last handle closes:
          - If the game (BESTLAPS Evo / UnrealEditor PIE / ACC / AC / AC Rally) is still running,
            its own handles keep Local\\acpmf_* alive -> reopen succeeds in <0.05 ms -> stay connected!
          - If the game actually closed, Local\\acpmf_* disappears immediately -> reopen fails -> clean disconnect!
        """
        saved_acr_checked = self._acr_checked_once
        saved_is_acr = self._is_ac_rally
        self._physics.close()
        self._graphics.close()
        self._static.close()
        self._connected = False
        if self._physics.open() and self._graphics.open() and self._static.open():
            self._connected = True
            self._acr_checked_once = saved_acr_checked
            self._is_ac_rally = saved_is_acr
            return True
        self.close()
        return False

    def _drain_evo_loopback_udp(self) -> None:
        """Keep Forza/F1 UDP sockets drained while BESTLAPS Evo is active so SimPro UDP loopback never hijacks."""
        for rdr in (self._forza, self._f1):
            if hasattr(rdr, "clear_buffer"):
                try:
                    rdr.clear_buffer()
                except Exception:
                    pass

    @property
    def is_connected(self) -> bool:
        return self._connected

    def connect(self) -> bool:
        if self._connected:
            return True
        if self._physics.open() and self._graphics.open() and self._static.open():
            self._connected = True
            return True
        self.close()
        return False

    def close(self) -> None:
        self._physics.close()
        self._graphics.close()
        self._static.close()
        self._evo_hd400.close()
        self._connected = False
        self._acr_checked_once = False
        self._is_ac_rally = False

    def read(self) -> Optional[ACCSnapshot]:
        now_m = time.monotonic()

        # Fast path: if a non-ACC simulator is pinned active, ONLY poll that simulator (zero wasted syscalls on 14 other games!)
        if self._active_alt_reader is not None:
            snap = self._active_alt_reader.read()
            if snap is not None:
                self._alt_miss_ticks = 0
                self._alt_last_seen_ts = now_m
                self._last_alt_snap = snap
                self._alt_proc_alive = True
                return snap

            self._alt_miss_ticks += 1
            silent_sec = (now_m - self._alt_last_seen_ts) if self._alt_last_seen_ts > 0.0 else 999.0

            # After 1.5s of silence (e.g. user left one sim in menu and opened another), probe other sims every 0.5s
            if silent_sec >= 1.5 and (now_m - self._alt_last_probe_ts) >= 0.50:
                self._alt_last_probe_ts = now_m
                if self.connect():
                    # Another Local\acpmf_* sim (BESTLAPS Evo / ACC / AC / AC Rally) opened!
                    self._active_alt_reader = None
                    self._last_alt_snap = None
                    self._alt_miss_ticks = 0
                    self._alt_proc_alive = False
                    self._last_packet_id = -1
                    self._stale_ticks = 0
                    self._last_fresh_ts = now_m
                    self._last_shm_alive_probe_ts = now_m
                else:
                    for alt in self._alt_readers:
                        if alt is self._active_alt_reader:
                            continue
                        alt_snap = alt.read()
                        if alt_snap is not None:
                            self._active_alt_reader = alt
                            self._last_alt_snap = alt_snap
                            self._alt_miss_ticks = 0
                            self._alt_last_seen_ts = now_m
                            self._alt_proc_alive = True
                            return alt_snap

            # If we switched to Local\acpmf_* above, fall through directly to the SHM path below
            if self._active_alt_reader is not None:
                # Grace hold: NEVER return None on transient ticks / loading screens / menus!
                if silent_sec < 3.5 and self._last_alt_snap is not None:
                    return self._make_held_snapshot(self._last_alt_snap, mark_off=(silent_sec >= 1.5))

                exes = self._alt_reader_exes.get(self._active_alt_reader, ())
                if exes:
                    # Check at most once every 2.0s whether the PC simulator process is still running (zero cost while driving)
                    if (now_m - self._alt_last_proc_check_ts) >= 2.0:
                        self._alt_last_proc_check_ts = now_m
                        self._alt_proc_alive = self._any_process_running(exes)
                    if self._alt_proc_alive and self._last_alt_snap is not None:
                        return self._make_held_snapshot(self._last_alt_snap, mark_off=True)
                elif silent_sec < 4.5 and self._last_alt_snap is not None:
                    # Console LAN UDP (GT7) grace window across loading screens
                    return self._make_held_snapshot(self._last_alt_snap, mark_off=True)

                # Simulator genuinely closed or console stream ended: unpin cleanly
                self._active_alt_reader = None
                self._last_alt_snap = None
                self._alt_miss_ticks = 0
                self._alt_proc_alive = False

        if not self._connected and not self.connect():
            for alt in self._alt_readers:
                alt_snap = alt.read()
                if alt_snap is not None:
                    self._active_alt_reader = alt
                    self._last_alt_snap = alt_snap
                    self._alt_miss_ticks = 0
                    self._alt_last_seen_ts = now_m
                    self._alt_proc_alive = True
                    return alt_snap
            return None

        try:
            physics = self._physics.read_struct(SPageFilePhysics)
            graphics = self._graphics.read_struct(SPageFileGraphic)
            static = self._static.read_struct(SPageFileStatic)
            if physics is None or graphics is None or static is None:
                self.close()
                return None

            # Instant O(1) BESTLAPS Evo detection via acVersion tag (zero kernel process scan!)
            ac_ver = (getattr(static, "acVersion", "") or "").split("\x00", 1)[0].strip()
            is_bestlaps_evo = (ac_ver == "BESTLAPS_EVO")

            pkt = int(physics.packetId) + int(graphics.packetId)
            is_dup = False
            if self._last_packet_id == -1:
                self._last_packet_id = pkt
                self._stale_ticks = 0
                self._last_fresh_ts = now_m
                self._last_shm_alive_probe_ts = now_m
            elif pkt == self._last_packet_id:
                is_dup = True
                self._stale_ticks += 1
                stale_sec = now_m - self._last_fresh_ts if self._last_fresh_ts > 0.0 else 0.0

                # While in menu/garage/pause, probe other real simulators every 0.5s so game switching stays instant
                if stale_sec >= 0.80 and (now_m - self._last_alt_probe_ts) >= 0.50:
                    self._last_alt_probe_ts = now_m
                    if is_bestlaps_evo:
                        self._drain_evo_loopback_udp()
                    for alt in self._alt_readers:
                        # Never let BESTLAPS Evo's own SimPro Manager Forza/F1 UDP bridge hijack BESTLAPS Evo!
                        if is_bestlaps_evo and (alt is self._forza or alt is self._f1):
                            continue
                        alt_snap = alt.read()
                        if alt_snap is not None:
                            self._stale_ticks = 0
                            self._last_packet_id = -1
                            self.close()
                            self._active_alt_reader = alt
                            self._last_alt_snap = alt_snap
                            self._alt_miss_ticks = 0
                            self._alt_last_seen_ts = now_m
                            self._alt_proc_alive = True
                            return alt_snap

                # Atomic kernel-refcount liveness probe every 2.0s once stale >= 2.0s:
                # - If the game is still open (menu/Garage 3D/pause/loading), stays 100% CONNECTED (ZERO flicker!).
                # - If the game actually closed, Local\acpmf_* disappears immediately -> clean instant disconnect!
                if stale_sec >= 2.0 and (now_m - self._last_shm_alive_probe_ts) >= 2.0:
                    self._last_shm_alive_probe_ts = now_m
                    if not self._probe_shm_still_owned():
                        self._stale_ticks = 0
                        self._last_packet_id = -1
                        return None
                if stale_sec >= 2.0:
                    graphics.status = 0
            else:
                self._last_packet_id = pkt
                self._stale_ticks = 0
                self._last_fresh_ts = now_m
                self._last_shm_alive_probe_ts = now_m
                if is_bestlaps_evo and (now_m - self._last_evo_udp_drain_ts) >= 2.0:
                    self._last_evo_udp_drain_ts = now_m
                    self._drain_evo_loopback_udp()

            if is_bestlaps_evo:
                static.smVersion = "BESTLAPS Evo"
                hd_sub = self._evo_hd400.drain_samples() if not is_dup else None
                return ACCSnapshot(
                    physics=physics,
                    graphics=graphics,
                    static=static,
                    is_duplicate_frame=is_dup,
                    hd_subsamples=hd_sub if hd_sub else None,
                )

            # Distinguish Assetto Corsa Rally (acr.exe) ONCE on connect (avoids CreateToolhelp32Snapshot kernel locks while racing!)
            if not self._acr_checked_once:
                self._is_ac_rally = self._is_acr_process_running()
                self._acr_checked_once = True
            if self._is_ac_rally:
                static.smVersion = "AC Rally"
                # AC Rally leaves graphics.status == 0 (AC_OFF) and isValidLap == 0 even when live on stage!
                if static.carModel and static.track and graphics.status == 0 and (physics.packetId > 0 or graphics.packetId > 0) and not is_dup:
                    graphics.status = 2  # AC_LIVE
                if graphics.status == 2:
                    graphics.isValidLap = 1

            return ACCSnapshot(physics=physics, graphics=graphics, static=static, is_duplicate_frame=is_dup)
        except Exception:
            self.close()
            return None
