"""
UDP Telemetry reader for EA SPORTS WRC (2023/2024/2025).
Listens non-blocking on UDP port 20779 (256KB RCVBUF, zero conflict with F1 20777 or DiRT 20778).
Extracts full rally stage telemetry: XYZ, speed, pedals, steering, RPM, gear, G-forces,
4-corner suspension travel, brake temps, wheel slip & valid stage status.
"""

import socket
import struct
import time
from dataclasses import dataclass
from typing import Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic

EA_WRC_UDP_PORT = 20779


@dataclass
class _EAWrcSnapshot:
    physics: SPageFilePhysics
    graphics: SPageFileGraphic
    static: SPageFileStatic


class EAWRCUDPReader:
    """Non-blocking UDP telemetry reader for EA SPORTS WRC."""

    def __init__(self, port: int = EA_WRC_UDP_PORT) -> None:
        self.port = port
        self._sock: Optional[socket.socket] = None
        self._last_rx: float = 0.0
        self._last_snap: Optional[_EAWrcSnapshot] = None
        self._packet_id: int = 0
        self._bind()

    def _bind(self) -> None:
        if self._sock is not None:
            return
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
            except OSError:
                pass
            s.bind(("0.0.0.0", self.port))
            s.setblocking(False)
            self._sock = s
        except OSError:
            self._sock = None

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def read(self) -> Optional[_EAWrcSnapshot]:
        if self._sock is None:
            self._bind()
            if self._sock is None:
                return None

        latest_data: Optional[bytes] = None
        while True:
            try:
                data, _ = self._sock.recvfrom(4096)
                if len(data) >= 160:
                    latest_data = data
            except BlockingIOError:
                break
            except OSError:
                break

        now = time.perf_counter()
        if latest_data is not None:
            snap = self._decode(latest_data)
            if snap is not None:
                self._last_snap = snap
                self._last_rx = now
                return snap

        if self._last_snap is not None and (now - self._last_rx) < 1.5:
            return self._last_snap
        return None

    def _decode(self, data: bytes) -> Optional[_EAWrcSnapshot]:
        try:
            n_floats = len(data) // 4
            if n_floats < 40:
                return None
            vals = struct.unpack_from(f"<{n_floats}f", data, 0)

            stage_time_s = float(vals[1]) if vals[1] >= 0 else 0.0
            stage_dist_m = float(vals[2]) if vals[2] >= 0 else 0.0
            progress = max(0.0, min(1.0, float(vals[3])))
            pos_x = float(vals[4])
            pos_y = float(vals[5])
            pos_z = float(vals[6])
            speed_ms = float(vals[7]) if abs(vals[7]) < 200 else 0.0
            speed_kmh = abs(speed_ms) * 3.6

            steer = max(-1.0, min(1.0, float(vals[29]))) if n_floats > 29 else 0.0
            throttle = max(0.0, min(1.0, float(vals[30]))) if n_floats > 30 else 0.0
            brake = max(0.0, min(1.0, float(vals[31]))) if n_floats > 31 else 0.0
            clutch = max(0.0, min(1.0, float(vals[32]))) if n_floats > 32 else 0.0
            raw_gear = int(round(vals[33])) if n_floats > 33 else 1
            gear = 0 if raw_gear < 0 else (1 if raw_gear == 0 else min(8, raw_gear + 1))

            lat_g = float(vals[34]) if n_floats > 34 and abs(vals[34]) < 15.0 else 0.0
            lon_g = float(vals[35]) if n_floats > 35 and abs(vals[35]) < 15.0 else 0.0
            rpm = int(abs(vals[37]) * 10.0) if n_floats > 37 and vals[37] > 0 else 0
            max_rpm = int(abs(vals[63]) * 10.0) if n_floats > 63 and vals[63] > 0 else 8500
            stage_len = float(vals[61]) if n_floats > 61 and vals[61] > 100 else max(stage_dist_m, 5000.0)

            self._packet_id += 1
            physics = SPageFilePhysics()
            physics.packetId = self._packet_id
            physics.gas = throttle
            physics.brake = brake
            physics.clutch = clutch
            physics.steerAngle = steer
            physics.gear = gear
            physics.rpms = max(0, min(20000, rpm))
            physics.speedKmh = speed_kmh
            physics.accG[0] = lat_g
            physics.accG[2] = lon_g

            # 4-corner suspension travel (RL=17, RR=18, FL=19, FR=20 -> ACC order FL, FR, RL, RR)
            if n_floats > 20:
                physics.suspensionTravel[0] = float(vals[19])
                physics.suspensionTravel[1] = float(vals[20])
                physics.suspensionTravel[2] = float(vals[17])
                physics.suspensionTravel[3] = float(vals[18])

            # 4-corner wheel slip estimate from wheel speeds (RL=25, RR=26, FL=27, FR=28)
            if n_floats > 28 and abs(speed_ms) > 1.0:
                w_spd = (vals[27], vals[28], vals[25], vals[26])
                for i in range(4):
                    physics.wheelSlip[i] = abs(float(w_spd[i]) - abs(speed_ms)) / max(1.0, abs(speed_ms))

            # 4-corner brake temperatures (RL=51, RR=52, FL=53, FR=54)
            if n_floats > 54:
                physics.brakeTemp[0] = max(0.0, float(vals[53]))
                physics.brakeTemp[1] = max(0.0, float(vals[54]))
                physics.brakeTemp[2] = max(0.0, float(vals[51]))
                physics.brakeTemp[3] = max(0.0, float(vals[52]))

            graphics = SPageFileGraphic()
            graphics.packetId = self._packet_id
            graphics.status = 2  # AC_LIVE
            graphics.session = 4  # Rally Stage / Time Attack
            graphics.iCurrentTime = int(stage_time_s * 1000)
            graphics.normalizedCarPosition = progress
            graphics.isValidLap = 1
            graphics.carCoordinates[0][0] = pos_x
            graphics.carCoordinates[0][1] = pos_y
            graphics.carCoordinates[0][2] = pos_z

            static = SPageFileStatic()
            static.smVersion = "EA SPORTS WRC"
            static.track = f"WRC Stage ({int(round(stage_len))}m)"[:32]
            static.carModel = "WRC Rally Car"
            static.trackSPlineLength = stage_len
            static.maxRpm = max(4000, min(18000, max_rpm))

            return _EAWrcSnapshot(physics=physics, graphics=graphics, static=static)
        except Exception:
            return None
