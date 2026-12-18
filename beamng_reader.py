"""
UDP Telemetry reader for BeamNG.drive (Native OutGauge port 4444 + OutSim port 4445).
Enable in BeamNG.drive: Options -> Other -> OutGauge / OutSim (IP 127.0.0.1, ports 4444 / 4445).
Includes automatic Start/Finish line gate detection (via XYZ origin crossing after >250m),
lap timer, turbo boost, water temperature, G-forces & 256KB UDP receive buffers.
"""

import math
import socket
import struct
import time
from dataclasses import dataclass
from typing import Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic

BEAMNG_OUTGAUGE_PORT = 4444
BEAMNG_OUTSIM_PORT = 4445


@dataclass
class _BeamNGSnapshot:
    physics: SPageFilePhysics
    graphics: SPageFileGraphic
    static: SPageFileStatic


class BeamNGUDPReader:
    """Non-blocking native OutGauge + OutSim UDP reader for BeamNG.drive."""

    def __init__(
        self,
        outgauge_port: int = BEAMNG_OUTGAUGE_PORT,
        outsim_port: int = BEAMNG_OUTSIM_PORT,
    ) -> None:
        self.outgauge_port = outgauge_port
        self.outsim_port = outsim_port
        self._og_sock: Optional[socket.socket] = None
        self._os_sock: Optional[socket.socket] = None
        self._last_rx: float = 0.0
        self._last_snap: Optional[_BeamNGSnapshot] = None
        self._packet_id: int = 0
        self._pos_xyz = (0.0, 0.0, 0.0)
        self._prev_pos_xyz: Optional[tuple[float, float, float]] = None
        self._sf_origin: Optional[tuple[float, float]] = None
        self._lap_start_ts: float = 0.0
        self._lap_dist_m: float = 0.0
        self._est_track_len_m: float = 2500.0
        self._completed_laps: int = 0
        self._last_lap_ms: int = 0
        self._left_sf_zone: bool = False
        self._heading: float = 0.0
        self._pitch: float = 0.0
        self._roll: float = 0.0
        self._acc_g = (0.0, 0.0, 0.0)
        self._bind()

    def _bind_port(self, port: int) -> Optional[socket.socket]:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
            except OSError:
                pass
            s.bind(("0.0.0.0", port))
            s.setblocking(False)
            return s
        except OSError:
            return None

    def _bind(self) -> None:
        if self._og_sock is None:
            self._og_sock = self._bind_port(self.outgauge_port)
        if self._os_sock is None:
            self._os_sock = self._bind_port(self.outsim_port)

    def close(self) -> None:
        for sock in (self._og_sock, self._os_sock):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        self._og_sock = None
        self._os_sock = None

    def read(self) -> Optional[_BeamNGSnapshot]:
        if self._og_sock is None and self._os_sock is None:
            self._bind()
            if self._og_sock is None and self._os_sock is None:
                return None

        # 1. Drain OutSim (position + velocity + pitch/roll/heading + G-forces)
        if self._os_sock is not None:
            while True:
                try:
                    os_data, _ = self._os_sock.recvfrom(1024)
                    if len(os_data) >= 64:
                        vals = struct.unpack_from("<I3f3f3f3f3i", os_data, 0)
                        self._heading = float(vals[4])
                        self._pitch = float(vals[5])
                        self._roll = float(vals[6])
                        self._acc_g = (float(vals[7]) / 9.81, float(vals[8]) / 9.81, float(vals[9]) / 9.81)
                        self._pos_xyz = (vals[13] / 65536.0, vals[15] / 65536.0, vals[14] / 65536.0)
                except BlockingIOError:
                    break
                except OSError:
                    break

        # 2. Drain OutGauge (RPM, gear, speed, turbo, waterTemp, fuel, pedals, car name)
        latest_og: Optional[bytes] = None
        if self._og_sock is not None:
            while True:
                try:
                    og_data, _ = self._og_sock.recvfrom(1024)
                    if len(og_data) >= 92:
                        latest_og = og_data
                except BlockingIOError:
                    break
                except OSError:
                    break

        now = time.perf_counter()
        if latest_og is not None:
            snap = self._decode_outgauge(latest_og, now)
            if snap is not None:
                self._last_snap = snap
                self._last_rx = now
                return snap

        if self._last_snap is not None and (now - self._last_rx) < 1.5:
            return self._last_snap
        return None

    def _decode_outgauge(self, data: bytes, now: float) -> Optional[_BeamNGSnapshot]:
        try:
            unpacked = struct.unpack_from("<I4sHBBfffffffIIfff", data, 0)
            car_raw = unpacked[1].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
            raw_gear = int(unpacked[3])  # 0=R, 1=N, 2=1st, ...
            speed_ms = max(0.0, float(unpacked[5]))
            speed_kmh = speed_ms * 3.6
            rpm = max(0, int(round(float(unpacked[6]))))
            turbo = max(0.0, float(unpacked[7]))
            water_temp = float(unpacked[8])
            fuel = max(0.0, float(unpacked[9]))
            throttle = max(0.0, min(1.0, float(unpacked[14])))
            brake = max(0.0, min(1.0, float(unpacked[15])))
            clutch = max(0.0, min(1.0, float(unpacked[16])))

            # Automatic lap timing & S/F gate detection via OutSim XYZ coordinates
            px, py, pz = self._pos_xyz
            has_pos = (abs(px) > 0.01 or abs(pz) > 0.01)
            if has_pos:
                if self._sf_origin is None and speed_kmh > 10.0:
                    self._sf_origin = (px, pz)
                    self._lap_start_ts = now
                    self._lap_dist_m = 0.0
                    self._left_sf_zone = False
                if self._prev_pos_xyz is not None:
                    step = math.hypot(px - self._prev_pos_xyz[0], pz - self._prev_pos_xyz[2])
                    if step < 40.0:
                        self._lap_dist_m += step
                    else:
                        # Teleport / reset car
                        self._sf_origin = (px, pz)
                        self._lap_start_ts = now
                        self._lap_dist_m = 0.0
                        self._left_sf_zone = False
                self._prev_pos_xyz = (px, py, pz)

                if self._sf_origin is not None:
                    dist_to_sf = math.hypot(px - self._sf_origin[0], pz - self._sf_origin[1])
                    if dist_to_sf > 40.0 and self._lap_dist_m > 120.0:
                        self._left_sf_zone = True
                    elif self._left_sf_zone and dist_to_sf < 18.0 and self._lap_dist_m > 300.0:
                        lap_ms = int((now - self._lap_start_ts) * 1000.0)
                        if lap_ms >= 10000:
                            self._last_lap_ms = lap_ms
                            self._est_track_len_m = max(400.0, self._lap_dist_m)
                            self._completed_laps += 1
                        self._lap_start_ts = now
                        self._lap_dist_m = 0.0
                        self._left_sf_zone = False
            elif speed_kmh > 5.0:
                if self._lap_start_ts == 0.0:
                    self._lap_start_ts = now
                if self._last_rx > 0.0:
                    self._lap_dist_m += speed_ms * max(0.0, min(0.5, now - self._last_rx))

            cur_time_ms = int((now - self._lap_start_ts) * 1000.0) if self._lap_start_ts > 0.0 else 0
            norm_pos = min(0.999, (self._lap_dist_m / max(400.0, self._est_track_len_m)))

            self._packet_id += 1
            physics = SPageFilePhysics()
            physics.packetId = self._packet_id
            physics.gas = throttle
            physics.brake = brake
            physics.clutch = clutch
            physics.gear = min(8, raw_gear)
            physics.rpms = min(20000, rpm)
            physics.speedKmh = speed_kmh
            physics.turboBoost = turbo
            physics.waterTemp = water_temp
            physics.fuel = fuel
            physics.heading = self._heading
            physics.pitch = self._pitch
            physics.roll = self._roll
            physics.accG[0] = self._acc_g[0]
            physics.accG[1] = self._acc_g[1]
            physics.accG[2] = self._acc_g[2]

            graphics = SPageFileGraphic()
            graphics.packetId = self._packet_id
            graphics.status = 2  # AC_LIVE
            graphics.session = 0
            graphics.completedLaps = self._completed_laps
            graphics.iCurrentTime = cur_time_ms
            graphics.iLastTime = self._last_lap_ms
            graphics.normalizedCarPosition = norm_pos
            graphics.isValidLap = 1
            graphics.carCoordinates[0][0] = px
            graphics.carCoordinates[0][1] = py
            graphics.carCoordinates[0][2] = pz

            static = SPageFileStatic()
            static.smVersion = "BeamNG.drive"
            static.track = "BeamNG Circuit"
            static.carModel = (car_raw or "BeamNG Vehicle")[:32]
            static.trackSPlineLength = self._est_track_len_m
            static.maxRpm = max(6500, rpm + 500)

            return _BeamNGSnapshot(physics=physics, graphics=graphics, static=static)
        except Exception:
            return None
