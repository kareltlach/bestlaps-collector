"""
BESTLAPS Sim3D -> SimPro Manager 3 (Magic Dash 4, Zeus GT LEDs, P700/P1000/P2000 P-HPR)
& SimHub Universal Dashboard Bridge.

Publishes live Simulador 3D BESTLAPS telemetry into standard Assetto Corsa Shared Memory
(Local\\acpmf_physics, Local\\acpmf_graphics, Local\\acpmf_static) ONLY while driving in
Simulador 3D and NEVER when a real simulator is running — so SimPro Manager 3, Magic Dash 4,
SimHub DDUs, LED strips & haptic pedals work plug-and-play at 60 Hz!
"""

from __future__ import annotations

import ctypes
import mmap
import sys
import time
from typing import Any, Dict, Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic


class Sim3DDashBridge:
    def __init__(self) -> None:
        self._mm_phys: Optional[mmap.mmap] = None
        self._mm_gfx: Optional[mmap.mmap] = None
        self._mm_stat: Optional[mmap.mmap] = None
        self._active: bool = False
        self._packet_id: int = 0
        self._last_car: str = ""
        self._last_track: str = ""
        self._last_update_ms: float = 0.0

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
            self.close()
            return False

    def publish(self, data: Dict[str, Any]) -> None:
        if not self._ensure_maps():
            return
        try:
            self._packet_id += 1
            self._active = True
            self._last_update_ms = time.perf_counter() * 1000.0

            car_name = str(data.get("carName") or "BESTLAPS GT3")[:32]
            track_name = str(data.get("trackName") or "Interlagos")[:32]
            max_rpm = int(data.get("maxRpm") or 8500)

            # Update Static block when car/track changes
            if car_name != self._last_car or track_name != self._last_track:
                self._last_car = car_name
                self._last_track = track_name
                st = SPageFileStatic()
                st.smVersion = "1.7"
                st.acVersion = "1.16.4"
                st.numberOfSessions = 1
                st.numCars = 1
                st.carModel = car_name
                st.track = track_name
                st.playerName = str(data.get("driverName") or "BESTLAPS")[:32]
                st.maxRpm = max_rpm
                st.maxFuel = float(data.get("maxFuel") or 80.0)
                st.hasDRS = 1
                st.hasERS = 0
                st.hasKERS = 0
                if self._mm_stat is not None:
                    self._mm_stat.seek(0)
                    self._mm_stat.write(bytes(st))

            # Update Physics block (RPM, gear, speed, pedals, steer, G-force, tyre temps, ABS/TC, DRS)
            ph = SPageFilePhysics()
            ph.packetId = self._packet_id
            ph.gas = max(0.0, min(1.0, float(data.get("throttlePct", 0.0)) / 100.0))
            ph.brake = max(0.0, min(1.0, float(data.get("brakePct", 0.0)) / 100.0))
            ph.fuel = max(0.0, float(data.get("fuelLiters", 50.0)))
            # AC gear encoding: 0 = R, 1 = N, 2 = 1st, 3 = 2nd ...
            raw_gear = int(data.get("gear", 1))
            ph.gear = 0 if raw_gear < 0 else (1 if raw_gear == 0 else raw_gear + 1)
            ph.rpms = max(0, int(data.get("rpm", 0)))
            ph.steerAngle = float(data.get("steerNorm", 0.0))
            ph.speedKmh = max(0.0, float(data.get("speedKmh", 0.0)))
            ph.accG[0] = float(data.get("latG", 0.0))
            ph.accG[1] = 0.0
            ph.accG[2] = float(data.get("longG", 0.0))
            ph.abs = 1.0 if data.get("absActive") else 0.0
            ph.tc = 1.0 if data.get("tcActive") else 0.0
            ph.drs = 1.0 if data.get("drsOpen") else 0.0
            ph.pitLimiterOn = 1 if data.get("pitLimiter") else 0
            ph.brakeBias = float(data.get("brakeBiasPct", 58.0)) / 100.0
            t_temp = float(data.get("tyreTempC", 82.0))
            for i in range(4):
                ph.tyreCoreTemperature[i] = t_temp
                ph.wheelsPressure[i] = 27.5
            if self._mm_phys is not None:
                self._mm_phys.seek(0)
                self._mm_phys.write(bytes(ph))

            # Update Graphics block (AC_LIVE = 2, lap times, lap count, progress, flags)
            gx = SPageFileGraphic()
            gx.packetId = self._packet_id
            gx.status = 2  # AC_LIVE
            gx.session = 0  # Practice/Hotlap
            gx.completedLaps = max(0, int(data.get("lapNumber", 1)) - 1)
            gx.position = max(1, int(data.get("position", 1)))
            gx.iCurrentTime = max(0, int(data.get("currentLapMs", 0)))
            gx.iLastTime = max(0, int(data.get("lastLapMs", 0)))
            gx.iBestTime = max(0, int(data.get("bestLapMs", 0)))
            gx.normalizedCarPosition = max(0.0, min(1.0, float(data.get("progress01", 0.0))))
            gx.flag = 2 if data.get("yellowFlag") else 0
            if self._mm_gfx is not None:
                self._mm_gfx.seek(0)
                self._mm_gfx.write(bytes(gx))
        except Exception:
            pass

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
        if self._mm_gfx is not None:
            try:
                gx = SPageFileGraphic()
                gx.status = 0  # AC_OFF
                self._mm_gfx.seek(0)
                self._mm_gfx.write(bytes(gx))
            except Exception:
                pass
        self._active = False
        # Close mappings so acc_reader never sees stale Local\acpmf_* after exiting Simulador 3D
        for attr in ("_mm_phys", "_mm_gfx", "_mm_stat"):
            mm = getattr(self, attr, None)
            if mm is not None:
                try:
                    mm.close()
                except Exception:
                    pass
                setattr(self, attr, None)

    def close(self) -> None:
        self.stop()
        for attr in ("_mm_phys", "_mm_gfx", "_mm_stat"):
            mm = getattr(self, attr, None)
            if mm is not None:
                try:
                    mm.close()
                except Exception:
                    pass
                setattr(self, attr, None)
