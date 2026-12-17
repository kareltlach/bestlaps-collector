"""
Windows Shared Memory reader for rFactor 2 (rFactor2SharedMemoryMapPlugin).
Reuses the native rF2/ISI shared memory layout from LMUSharedMemoryReader,
activating specifically when rFactor2.exe is running so LMU and rFactor 2
are cleanly separated and both align with the official Racelogic track database.
"""

import ctypes
from typing import Optional

from lmu_reader import LMUSharedMemoryReader


def _is_rfactor2_running() -> bool:
    try:
        TH32CS_SNAPPROCESS = 0x00000002

        class _PE32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", ctypes.c_uint32),
                ("cntUsage", ctypes.c_uint32),
                ("th32ProcessID", ctypes.c_uint32),
                ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", ctypes.c_uint32),
                ("cntThreads", ctypes.c_uint32),
                ("th32ParentProcessID", ctypes.c_uint32),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", ctypes.c_uint32),
                ("szExeFile", ctypes.c_wchar * 260),
            ]

        k32 = ctypes.windll.kernel32
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == -1:
            return False
        try:
            pe = _PE32W()
            pe.dwSize = ctypes.sizeof(_PE32W)
            if k32.Process32FirstW(snap, ctypes.byref(pe)):
                while True:
                    if pe.szExeFile.lower() in ("rfactor2.exe", "rfactor2 dedicated.exe"):
                        return True
                    if not k32.Process32NextW(snap, ctypes.byref(pe)):
                        break
        finally:
            k32.CloseHandle(snap)
    except Exception:
        return False
    return False


class RFactor2SharedMemoryReader:
    """Shared Memory reader for rFactor 2 using the official rF2 Shared Memory Map Plugin."""

    def __init__(self) -> None:
        self._inner = LMUSharedMemoryReader()
        self._check_tick: int = 0
        self._running: bool = False

    def read(self):
        self._check_tick += 1
        if self._check_tick % 60 == 1:
            self._running = _is_rfactor2_running()
        if not self._running:
            return None
        snap = self._inner.read()
        if snap is not None:
            snap.static.smVersion = "rFactor 2"
        return snap

    def close(self) -> None:
        self._inner.close()
