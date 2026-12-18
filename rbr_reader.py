"""
UDP Telemetry reader for Richard Burns Rally (RallySimFans / NGP UDP port 6776).
Enable in RSF Launcher -> Telemetry -> UDP Telemetry (127.0.0.1:6776).
Maps full NGP 664-byte rally telemetry (XYZ, speed, RPM, gear, pedals, steering, G-forces,
4-corner suspension travel, brake/tyre temperatures, stage progress & valid stage flag).
"""

import socket
import struct
import time
from dataclasses import dataclass
from typing import Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic

RBR_UDP_PORT = 6776


@dataclass
class _RBRSnapshot:
    physics: SPageFilePhysics
    graphics: SPageFileGraphic
    static: SPageFileStatic


class RBRUDPReader:
    """Non-blocking native NGP/RSF UDP telemetry reader for Richard Burns Rally."""

    def __init__(self, port: int = RBR_UDP_PORT) -> None:
        self.port = port
        self._sock: Optional[socket.socket] = None
        self._last_rx: float = 0.0
        self._last_snap: Optional[_RBRSnapshot] = None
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

    def read(self) -> Optional[_RBRSnapshot]:
        if self._sock is None:
            self._bind()
            if self._sock is None:
                return None

        latest_data: Optional[bytes] = None
        while True:
            try:
                data, _ = self._sock.recvfrom(2048)
                if len(data) >= 180:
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

    def _decode(self, data: bytes) -> Optional[_RBRSnapshot]:
        try:
            header = struct.unpack_from("<Iiffff5fi2f", data, 0)
            stage_progress = float(header[2])
            race_time_s = max(0.0, float(header[3]))
            dist_to_end = max(0.0, float(header[5]))
            steer = max(-1.0, min(1.0, float(header[6])))
            throttle = max(0.0, min(1.0, float(header[7])))
            brake = max(0.0, min(1.0, float(header[8])))
            clutch = max(0.0, min(1.0, float(header[10])))
            raw_gear = int(header[11])

            car_block = struct.unpack_from("<i4f", data, 56)
            speed_kmh = max(0.0, abs(float(car_block[1])))
            pos_x = float(car_block[2])
            pos_y = float(car_block[3])
            pos_z = float(car_block[4])

            # Orientation & linear accelerations in NGP struct (bytes 76..124)
            roll = pitch = yaw = 0.0
            lat_g = vert_g = lon_g = 0.0
            if len(data) >= 140:
                roll, pitch, yaw = struct.unpack_from("<3f", data, 76)
                ax, ay, az = struct.unpack_from("<3f", data, 100)
                lat_g = max(-10.0, min(10.0, float(ax) / 9.81))
                vert_g = max(-10.0, min(10.0, float(az) / 9.81))
                lon_g = max(-10.0, min(10.0, float(ay) / 9.81))

            rpm = 0
            water_temp = 0.0
            if len(data) >= 240:
                rpm_val = struct.unpack_from("<f", data, 212)[0]
                if 0 < rpm_val < 20000:
                    rpm = int(round(rpm_val))
                wt_val = struct.unpack_from("<f", data, 224)[0]
                if 200.0 < wt_val < 420.0:
                    water_temp = wt_val - 273.15
                elif 10.0 < wt_val < 150.0:
                    water_temp = wt_val

            total_len = max(1000.0, stage_progress + dist_to_end)
            norm_pos = max(0.0, min(1.0, stage_progress / total_len))

            self._packet_id += 1
            physics = SPageFilePhysics()
            physics.packetId = self._packet_id
            physics.gas = throttle
            physics.brake = brake
            physics.clutch = clutch
            physics.steerAngle = steer
            physics.gear = max(0, min(8, raw_gear))
            physics.rpms = rpm
            physics.speedKmh = speed_kmh
            physics.waterTemp = water_temp
            physics.roll = float(roll)
            physics.pitch = float(pitch)
            physics.heading = float(yaw)
            physics.accG[0] = lat_g
            physics.accG[1] = vert_g
            physics.accG[2] = lon_g

            # NGP 4-wheel blocks (LF, RF, LB, RB) starting at byte 256 (each ~100 bytes: suspension deflection + brake/tyre temp)
            if len(data) >= 656:
                for wi in range(4):
                    w_off = 256 + wi * 100
                    try:
                        deflection, _vel = struct.unpack_from("<2f", data, w_off + 8)
                        brake_t, tyre_t = struct.unpack_from("<2f", data, w_off + 44)
                        if -2.0 < deflection < 2.0:
                            physics.suspensionTravel[wi] = abs(float(deflection))
                        if 250.0 < brake_t < 1500.0:
                            physics.brakeTemp[wi] = float(brake_t) - 273.15
                        if 250.0 < tyre_t < 450.0:
                            physics.tyreCoreTemperature[wi] = float(tyre_t) - 273.15
                    except Exception:
                        pass

            graphics = SPageFileGraphic()
            graphics.packetId = self._packet_id
            graphics.status = 2
            graphics.session = 4
            graphics.iCurrentTime = int(race_time_s * 1000)
            graphics.normalizedCarPosition = norm_pos
            graphics.isValidLap = 1
            graphics.carCoordinates[0][0] = pos_x
            graphics.carCoordinates[0][1] = pos_y
            graphics.carCoordinates[0][2] = pos_z

            static = SPageFileStatic()
            static.smVersion = "RBR"
            static.track = f"RBR Stage #{header[1]}"[:32]
            static.carModel = f"RBR Car #{car_block[0]}"[:32]
            static.trackSPlineLength = total_len
            static.maxRpm = 8500

            return _RBRSnapshot(physics=physics, graphics=graphics, static=static)
        except Exception:
            return None
