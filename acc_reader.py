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
        self._active_alt_reader = None
        self._alt_miss_ticks: int = 0
        self._alt_last_seen_ts: float = 0.0
        self._connected: bool = False
        self._last_packet_id: int = -1
        self._stale_ticks: int = 0
        self._last_fresh_ts: float = 0.0
        self._last_alt_probe_ts: float = 0.0
        self._acr_checked_once: bool = False
        self._is_ac_rally: bool = False

    @staticmethod
    def _is_acr_process_running() -> bool:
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
                        exe = pe.szExeFile.lower()
                        if exe in ("acr.exe", "acrally.exe", "assettocorsarally.exe", "acr-win64-shipping.exe", "assettocorsarally-win64-shipping.exe"):
                            return True
                        if not k32.Process32NextW(snap, ctypes.byref(pe)):
                            break
            finally:
                k32.CloseHandle(snap)
        except Exception:
            pass
        return False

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
                return snap
            self._alt_miss_ticks += 1
            # Wall-clock 1.2s unpin (fixes old 45*0.5s=22.5s stall!) -> instant real-time game switching!
            if (now_m - self._alt_last_seen_ts) < 1.2 and self._alt_miss_ticks < 6:
                return None
            # Simulator disconnected or went silent: unpin immediately so auto-detect switches to the new game!
            self._active_alt_reader = None
            self._alt_miss_ticks = 0

        if not self._connected and not self.connect():
            for alt in self._alt_readers:
                alt_snap = alt.read()
                if alt_snap is not None:
                    self._active_alt_reader = alt
                    self._alt_miss_ticks = 0
                    self._alt_last_seen_ts = now_m
                    return alt_snap
            return None

        try:
            physics = self._physics.read_struct(SPageFilePhysics)
            graphics = self._graphics.read_struct(SPageFileGraphic)
            static = self._static.read_struct(SPageFileStatic)
            if physics is None or graphics is None or static is None:
                self.close()
                return None

            pkt = int(physics.packetId) + int(graphics.packetId)
            is_dup = False
            if pkt == self._last_packet_id:
                is_dup = True
                self._stale_ticks += 1
                stale_sec = now_m - self._last_fresh_ts if self._last_fresh_ts > 0.0 else 0.0
                if stale_sec >= 0.50 and (now_m - self._last_alt_probe_ts) >= 0.35:
                    self._last_alt_probe_ts = now_m
                    # Check if another simulator became active -> switch & pin immediately (<1s)!
                    for alt in self._alt_readers:
                        alt_snap = alt.read()
                        if alt_snap is not None:
                            self._stale_ticks = 0
                            self._last_packet_id = -1
                            self.close()
                            self._active_alt_reader = alt
                            self._alt_miss_ticks = 0
                            self._alt_last_seen_ts = now_m
                            return alt_snap
                if stale_sec >= 1.80:
                    # Game closed or frozen (or stale mapping left open by external tool): release handles cleanly
                    self._stale_ticks = 0
                    self._last_packet_id = -1
                    self.close()
                    return None
            else:
                self._last_packet_id = pkt
                self._stale_ticks = 0
                self._last_fresh_ts = now_m

            # Instant O(1) BESTLAPS Evo detection via acVersion tag (zero kernel process scan!)
            ac_ver = (getattr(static, "acVersion", "") or "").split("\x00", 1)[0].strip()
            if ac_ver == "BESTLAPS_EVO":
                static.smVersion = "BESTLAPS Evo"
                return ACCSnapshot(physics=physics, graphics=graphics, static=static, is_duplicate_frame=is_dup)

            # Distinguish Assetto Corsa Rally (acr.exe) ONCE on connect (avoids CreateToolhelp32Snapshot kernel locks while racing!)
            if not self._acr_checked_once:
                self._is_ac_rally = self._is_acr_process_running()
                self._acr_checked_once = True
            if self._is_ac_rally:
                static.smVersion = "AC Rally"
                # AC Rally leaves graphics.status == 0 (AC_OFF) and isValidLap == 0 even when live on stage!
                if static.carModel and static.track and graphics.status == 0 and (physics.packetId > 0 or graphics.packetId > 0):
                    graphics.status = 2  # AC_LIVE
                if graphics.status == 2:
                    graphics.isValidLap = 1

            return ACCSnapshot(physics=physics, graphics=graphics, static=static, is_duplicate_frame=is_dup)
        except Exception:
            self.close()
            return None
