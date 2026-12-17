"""
Windows Shared Memory reader for Assetto Corsa Competizione (ACC).
Uses Win32 OpenFileMappingW(FILE_MAP_READ) so it ONLY opens existing mappings
created by ACC and NEVER creates/locks Local\\acpmf_* before ACC launches.
"""

import ctypes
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
        self._connected: bool = False
        self._last_packet_id: int = -1
        self._stale_ticks: int = 0
        self._acr_check_counter: int = 0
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

    def read(self) -> Optional[ACCSnapshot]:
        if not self._connected and not self.connect():
            ac_evo_snap = self._ac_evo.read()
            if ac_evo_snap is not None:
                return ac_evo_snap
            lmu_snap = self._lmu.read()
            if lmu_snap is not None:
                return lmu_snap
            ir_snap = self._iracing.read()
            if ir_snap is not None:
                return ir_snap
            ams2_snap = self._ams2.read()
            if ams2_snap is not None:
                return ams2_snap
            rrre_snap = self._raceroom.read()
            if rrre_snap is not None:
                return rrre_snap
            gt7_snap = self._gt7.read()
            if gt7_snap is not None:
                return gt7_snap
            forza_snap = self._forza.read()
            if forza_snap is not None:
                return forza_snap
            f1_snap = self._f1.read()
            if f1_snap is not None:
                return f1_snap
            dirt_snap = self._dirt.read()
            if dirt_snap is not None:
                return dirt_snap
            rf2_snap = self._rf2.read()
            if rf2_snap is not None:
                return rf2_snap
            wrc_snap = self._ea_wrc.read()
            if wrc_snap is not None:
                return wrc_snap
            beamng_snap = self._beamng.read()
            if beamng_snap is not None:
                return beamng_snap
            kk_snap = self._kartkraft.read()
            if kk_snap is not None:
                return kk_snap
            return self._rbr.read()

        try:
            physics = self._physics.read_struct(SPageFilePhysics)
            graphics = self._graphics.read_struct(SPageFileGraphic)
            static = self._static.read_struct(SPageFileStatic)
            if physics is None or graphics is None or static is None:
                self.close()
                return None

            pkt = int(physics.packetId) + int(graphics.packetId)
            if pkt == self._last_packet_id:
                self._stale_ticks += 1
                if self._stale_ticks > 60:
                    # Check if another simulator became active -> switch immediately!
                    for alt in (self._ac_evo, self._rf2, self._lmu, self._iracing, self._ams2, self._raceroom, self._gt7, self._forza, self._f1, self._dirt, self._ea_wrc, self._beamng, self._kartkraft, self._rbr):
                        alt_snap = alt.read()
                        if alt_snap is not None:
                            self._stale_ticks = 0
                            self._last_packet_id = -1
                            self.close()
                            return alt_snap
                if self._stale_ticks > 400:
                    # Game closed or frozen: release handles so other sims can be detected
                    self._stale_ticks = 0
                    self._last_packet_id = -1
                    self.close()
                    return None
            else:
                self._last_packet_id = pkt
                self._stale_ticks = 0

            # Distinguish Assetto Corsa Rally (acr.exe) which shares Local\acpmf_* with ACC
            if self._acr_check_counter % 120 == 0:
                self._is_ac_rally = self._is_acr_process_running()
            self._acr_check_counter += 1
            if self._is_ac_rally:
                static.smVersion = "AC Rally"
                # AC Rally leaves graphics.status == 0 (AC_OFF) and isValidLap == 0 even when live on stage!
                if static.carModel and static.track and graphics.status == 0 and (physics.packetId > 0 or graphics.packetId > 0):
                    graphics.status = 2  # AC_LIVE
                if graphics.status == 2:
                    graphics.isValidLap = 1

            return ACCSnapshot(physics=physics, graphics=graphics, static=static)
        except Exception:
            self.close()
            return None
