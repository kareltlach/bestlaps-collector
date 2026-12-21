"""
BESTLAPS Sim3D -> SimPro Manager 3 (Magic Dash 4, Zeus GT LEDs, P700/P1000/P2000 P-HPR)
& SimHub Universal Dashboard Bridge.

Publishes full 60 Hz Assetto Corsa / ACC Shared Memory (Local\\acpmf_physics,
Local\\acpmf_graphics, Local\\acpmf_static) ONLY while driving in Simulador 3D BESTLAPS
and cleanly releases all handles on exit so ACC is never falsely triggered.
"""

from __future__ import annotations

import ctypes
import mmap
import sys
import time
from typing import Any, Dict, Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic


def _fmt_ac_time(ms: int) -> str:
    if ms <= 0:
        return "--:--.---"
    mins = ms // 60000
    secs = (ms % 60000) // 1000
    rem = ms % 1000
    return f"{mins:02d}:{secs:02d}.{rem:03d}"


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

    def publish(self, data: Dict[str, Any]) -> bool:
        if not self._ensure_maps():
            return False
        try:
            self._packet_id += 1
            self._active = True
            self._last_update_ms = time.perf_counter() * 1000.0

            car_name = str(data.get("carName") or "BESTLAPS GT3")[:32]
            track_name = str(data.get("trackName") or "Interlagos")[:32]
            max_rpm = max(3000, int(data.get("maxRpm") or 8500))
            speed_kmh = max(0.0, float(data.get("speedKmh", 0.0)))
            speed_ms = speed_kmh / 3.6
            wheel_rad_s = speed_ms / 0.33

            # 1) Static block (car model, track, maxRpm, maxFuel, DRS flags)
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

            # 2) Physics block (RPM, gear, speed, pedals, steer, G-force, tyre temps, ABS/TC/Slip for P-HPR & SimHub!)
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

            # Tactile channels read by SimPro P-HPR & SimHub ShakeIt
            ph.absVibrations = 0.85 if abs_on else 0.0
            ph.slipVibrations = max(front_slip, rear_slip)
            ph.kerbVibration = 0.45 if data.get("yellowFlag") else 0.0
            ph.gVibrations = min(1.0, (abs(lat_g) + abs(long_g)) * 0.25)

            if self._mm_phys is not None:
                self._mm_phys.seek(0)
                self._mm_phys.write(bytes(ph))

            # 3) Graphics block (AC_LIVE = 2, formatted lap times for Magic Dash 4 & SimHub DDUs!)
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
            return True
        except Exception:
            return False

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
