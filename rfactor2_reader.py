"""
Windows Shared Memory reader for rFactor 2 (rFactor2SharedMemoryMapPlugin).
Reuses the native rF2/ISI shared memory layout from LMUSharedMemoryReader,
activating specifically when rFactor2.exe is running (checked ONCE only when
$rFactor2SMMP_Telemetry$ actually opens — ZERO CreateToolhelp32Snapshot calls
while idle or racing!).
"""

import ctypes
from ctypes import wintypes
from typing import Optional

from lmu_reader import LMUSharedMemoryReader

_FILE_MAP_READ = 0x0004
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k32.OpenFileMappingW.restype = wintypes.HANDLE
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.restype = wintypes.BOOL


def _has_rf2_shared_mem() -> bool:
    try:
        h = _k32.OpenFileMappingW(_FILE_MAP_READ, False, "$rFactor2SMMP_Telemetry$")
        if h:
            _k32.CloseHandle(h)
            return True
    except Exception:
        pass
    return False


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

        snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == wintypes.HANDLE(-1).value:
            return False
        try:
            pe = _PE32W()
            pe.dwSize = ctypes.sizeof(_PE32W)
            if _k32.Process32FirstW(snap, ctypes.byref(pe)):
                while True:
                    if pe.szExeFile.lower() in ("rfactor2.exe", "rfactor2 dedicated.exe"):
                        return True
                    if not _k32.Process32NextW(snap, ctypes.byref(pe)):
                        break
        finally:
            _k32.CloseHandle(snap)
    except Exception:
        return False
    return False


class RFactor2SharedMemoryReader:
    """Shared Memory reader for rFactor 2 using the official rF2 Shared Memory Map Plugin."""

    def __init__(self) -> None:
        self._inner = LMUSharedMemoryReader()
        self._checked_for_current_mapping: bool = False
        self._is_rf2_owner: bool = False

    def read(self):
        if not self._checked_for_current_mapping:
            if not _has_rf2_shared_mem():
                return None
            # Shared memory exists: verify ONCE whether rFactor2.exe owns it (vs LMU)
            self._is_rf2_owner = _is_rfactor2_running()
            self._checked_for_current_mapping = True

        if not self._is_rf2_owner:
            # Re-verify only if mapping closes later
            if not _has_rf2_shared_mem():
                self._checked_for_current_mapping = False
            return None

        snap = self._inner.read()
        if snap is None:
            self._checked_for_current_mapping = False
            self._is_rf2_owner = False
            return None
        snap.static.smVersion = "rFactor 2"
        return snap

    def close(self) -> None:
        self._checked_for_current_mapping = False
        self._is_rf2_owner = False
        self._inner.close()
