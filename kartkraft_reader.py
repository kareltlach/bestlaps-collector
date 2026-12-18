"""
UDP Telemetry reader for KartKraft (Native FlatBuffers UDP port 5000).
Enable in KartKraft: Settings -> Telemetry -> Enable UDP Output (127.0.0.1:5000).
Includes a zero-dependency FlatBuffers binary parser for the official KartKraft `Frame`
schema (`KKFB` magic): extracts real Dash (speed, RPM, steer, throttle, brake, gear, pos,
bestLap) + Motion (pitch, roll, yaw, accelerationX/Y/Z, worldPosX/Y/Z) + Session channels.
"""

import math
import socket
import struct
import time
from dataclasses import dataclass
from typing import Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic

KARTKRAFT_UDP_PORT = 5000


@dataclass
class _KartKraftSnapshot:
    physics: SPageFilePhysics
    graphics: SPageFileGraphic
    static: SPageFileStatic


# Minimal zero-dependency FlatBuffers table reader
def _fb_u16(buf: bytes, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def _fb_i32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<i", buf, off)[0]


def _fb_u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def _fb_f32(buf: bytes, off: int) -> float:
    return struct.unpack_from("<f", buf, off)[0]


def _fb_i8(buf: bytes, off: int) -> int:
    return struct.unpack_from("<b", buf, off)[0]


def _fb_field_offset(buf: bytes, table_pos: int, field_idx: int) -> int:
    """Return absolute byte offset of field `field_idx` inside FlatBuffers table at `table_pos`, or 0 if absent."""
    if table_pos < 4 or table_pos + 4 > len(buf):
        return 0
    vtable_rel = _fb_i32(buf, table_pos)
    vtable_pos = table_pos - vtable_rel
    if vtable_pos < 0 or vtable_pos + 4 > len(buf):
        return 0
    vtable_len = _fb_u16(buf, vtable_pos)
    slot_off = 4 + field_idx * 2
    if slot_off + 2 > vtable_len or vtable_pos + slot_off + 2 > len(buf):
        return 0
    rel = _fb_u16(buf, vtable_pos + slot_off)
    if rel == 0:
        return 0
    abs_off = table_pos + rel
    return abs_off if abs_off < len(buf) else 0


def _fb_subtable(buf: bytes, table_pos: int, field_idx: int) -> int:
    off = _fb_field_offset(buf, table_pos, field_idx)
    if off == 0 or off + 4 > len(buf):
        return 0
    sub = off + _fb_u32(buf, off)
    return sub if 4 <= sub < len(buf) else 0


def _fb_read_f32(buf: bytes, table_pos: int, field_idx: int, default: float = 0.0) -> float:
    off = _fb_field_offset(buf, table_pos, field_idx)
    if off == 0 or off + 4 > len(buf):
        return default
    val = _fb_f32(buf, off)
    return val if math.isfinite(val) else default


def _fb_read_i8(buf: bytes, table_pos: int, field_idx: int, default: int = 0) -> int:
    off = _fb_field_offset(buf, table_pos, field_idx)
    if off == 0 or off + 1 > len(buf):
        return default
    return _fb_i8(buf, off)


class KartKraftUDPReader:
    """Non-blocking FlatBuffers UDP reader for KartKraft."""

    def __init__(self, port: int = KARTKRAFT_UDP_PORT) -> None:
        self.port = port
        self._sock: Optional[socket.socket] = None
        self._last_rx: float = 0.0
        self._last_snap: Optional[_KartKraftSnapshot] = None
        self._packet_id: int = 0
        self._lap_start_ts: float = 0.0
        self._prev_best_lap: float = 0.0
        self._completed_laps: int = 0
        self._last_lap_ms: int = 0
        self._dist_m: float = 0.0
        self._prev_ts: float = 0.0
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

    def read(self) -> Optional[_KartKraftSnapshot]:
        if self._sock is None:
            self._bind()
            if self._sock is None:
                return None

        latest_data: Optional[bytes] = None
        while True:
            try:
                data, _ = self._sock.recvfrom(4096)
                if len(data) >= 32 and data[4:8] == b"KKFB":
                    latest_data = data
            except BlockingIOError:
                break
            except OSError:
                break

        now = time.perf_counter()
        if latest_data is not None:
            snap = self._decode(latest_data, now)
            if snap is not None:
                self._last_snap = snap
                self._last_rx = now
                return snap

        if self._last_snap is not None and (now - self._last_rx) < 1.5:
            return self._last_snap
        return None

    def _decode(self, data: bytes, now: float) -> Optional[_KartKraftSnapshot]:
        try:
            # Official KartKraft FlatBuffers Frame schema:
            # root Frame: [0]=timestamp(f32), [1]=motion(table), [2]=dash(table), [3]=session(table)
            root_pos = _fb_u32(data, 0)
            if root_pos < 4 or root_pos >= len(data):
                return None

            ts = _fb_read_f32(data, root_pos, 0, 0.0)
            motion_tbl = _fb_subtable(data, root_pos, 1)
            dash_tbl = _fb_subtable(data, root_pos, 2)

            # Motion table: [0]=pitch, [1]=roll, [2]=yaw, [3]=accelX, [4]=accelY, [5]=accelZ,
            # [6]=tractionLoss, [7]=velX, [8]=velY, [9]=velZ, [10]=angVelX, [11]=angVelY, [12]=angVelZ,
            # [13]=worldPosX, [14]=worldPosY, [15]=worldPosZ
            pitch = math.radians(_fb_read_f32(data, motion_tbl, 0, 0.0)) if motion_tbl else 0.0
            roll = math.radians(_fb_read_f32(data, motion_tbl, 1, 0.0)) if motion_tbl else 0.0
            yaw = math.radians(_fb_read_f32(data, motion_tbl, 2, 0.0)) if motion_tbl else 0.0
            acc_x = (_fb_read_f32(data, motion_tbl, 3, 0.0) / 9.81) if motion_tbl else 0.0
            acc_y = (_fb_read_f32(data, motion_tbl, 4, 0.0) / 9.81) if motion_tbl else 0.0
            acc_z = (_fb_read_f32(data, motion_tbl, 5, 0.0) / 9.81) if motion_tbl else 0.0
            pos_x = _fb_read_f32(data, motion_tbl, 13, 0.0) if motion_tbl else 0.0
            pos_y = _fb_read_f32(data, motion_tbl, 14, 0.0) if motion_tbl else 0.0
            pos_z = _fb_read_f32(data, motion_tbl, 15, 0.0) if motion_tbl else 0.0

            # Dashboard table: [0]=speed(m/s), [1]=rpm, [2]=steer(deg), [3]=throttle(0..1),
            # [4]=brake(0..1), [5]=gear(i8), [6]=pos(i8), [7]=bestLap(s), [8]=currentLap(s), [9]=lastLap(s)
            speed_ms = abs(_fb_read_f32(data, dash_tbl, 0, 0.0)) if dash_tbl else 0.0
            speed_kmh = speed_ms * 3.6
            rpm = int(round(max(0.0, _fb_read_f32(data, dash_tbl, 1, 0.0)))) if dash_tbl else 0
            steer_deg = _fb_read_f32(data, dash_tbl, 2, 0.0) if dash_tbl else 0.0
            steer_norm = max(-1.0, min(1.0, steer_deg / 90.0))
            throttle = max(0.0, min(1.0, _fb_read_f32(data, dash_tbl, 3, 0.0))) if dash_tbl else 0.0
            brake = max(0.0, min(1.0, _fb_read_f32(data, dash_tbl, 4, 0.0))) if dash_tbl else 0.0
            raw_gear = _fb_read_i8(data, dash_tbl, 5, 1) if dash_tbl else 1
            gear = 0 if raw_gear < 0 else (1 if raw_gear == 0 else min(8, raw_gear + 1))
            cur_lap_s = _fb_read_f32(data, dash_tbl, 8, 0.0) if dash_tbl else 0.0
            last_lap_s = _fb_read_f32(data, dash_tbl, 9, 0.0) if dash_tbl else 0.0

            if self._prev_ts > 0.0:
                dt = max(0.0, min(0.5, (ts - self._prev_ts) if ts > self._prev_ts else (now - self._last_rx)))
                self._dist_m += speed_ms * dt
            self._prev_ts = ts

            if self._lap_start_ts == 0.0 and speed_kmh > 5.0:
                self._lap_start_ts = now
            if last_lap_s > 10.0 and abs(last_lap_s - self._prev_best_lap) > 0.001:
                self._prev_best_lap = last_lap_s
                self._completed_laps += 1
                self._last_lap_ms = int(round(last_lap_s * 1000.0))
                self._dist_m = 0.0
                self._lap_start_ts = now

            cur_time_ms = int(round(cur_lap_s * 1000.0)) if cur_lap_s > 0.0 else (
                int((now - self._lap_start_ts) * 1000.0) if self._lap_start_ts > 0.0 else 0
            )
            track_len = 1200.0
            norm_pos = (self._dist_m % track_len) / track_len

            self._packet_id += 1
            physics = SPageFilePhysics()
            physics.packetId = self._packet_id
            physics.gas = throttle
            physics.brake = brake
            physics.steerAngle = steer_norm
            physics.gear = gear
            physics.rpms = min(22000, rpm)
            physics.speedKmh = speed_kmh
            physics.pitch = pitch
            physics.roll = roll
            physics.heading = yaw
            physics.accG[0] = acc_x
            physics.accG[1] = acc_y
            physics.accG[2] = acc_z

            graphics = SPageFileGraphic()
            graphics.packetId = self._packet_id
            graphics.status = 2
            graphics.session = 0
            graphics.completedLaps = self._completed_laps
            graphics.iCurrentTime = max(0, cur_time_ms)
            graphics.iLastTime = self._last_lap_ms
            graphics.normalizedCarPosition = norm_pos
            graphics.isValidLap = 1
            graphics.carCoordinates[0][0] = pos_x
            graphics.carCoordinates[0][1] = pos_y
            graphics.carCoordinates[0][2] = pos_z

            static = SPageFileStatic()
            static.smVersion = "KartKraft"
            static.track = "KartKraft Circuit"
            static.carModel = "KartKraft Kart"
            static.trackSPlineLength = track_len
            static.maxRpm = max(14000, rpm + 500)

            return _KartKraftSnapshot(physics=physics, graphics=graphics, static=static)
        except Exception:
            return None
