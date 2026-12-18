"""
UDP Telemetry reader for Gran Turismo 7 (PS5 / PS4) over local Wi-Fi / LAN.
Sends UDP heartbeat 'A' to port 33739 (broadcast 255.255.255.255) and listens
on UDP port 33740, decrypting the 296-byte Salsa20 packet in pure Python
(zero external dependencies) and mapping it into ACCSnapshot.
"""

import socket
import math
import struct
import time
from typing import Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic

GT7_KEY = b"Simulator Interface Packet GT7 ver 0.0"[:32]
GT7_SEND_PORT = 33739
GT7_RECV_PORT = 33740


def _rotl32(v: int, c: int) -> int:
    return ((v << c) & 0xFFFFFFFF) | (v >> (32 - c))


def _salsa20_block(key: bytes, nonce: bytes, counter: int = 0) -> bytes:
    """Pure-Python Salsa20 64-byte keystream block."""
    sigma = b"expand 32-byte k"
    k = struct.unpack("<8I", key)
    n = struct.unpack("<2I", nonce)
    s = struct.unpack("<4I", sigma)
    state = [
        s[0], k[0], k[1], k[2],
        k[3], s[1], n[0], n[1],
        counter & 0xFFFFFFFF, (counter >> 32) & 0xFFFFFFFF, s[2], k[4],
        k[5], k[6], k[7], s[3],
    ]
    x = list(state)
    for _ in range(10):
        # Column rounds
        x[4] ^= _rotl32((x[0] + x[12]) & 0xFFFFFFFF, 7)
        x[8] ^= _rotl32((x[4] + x[0]) & 0xFFFFFFFF, 9)
        x[12] ^= _rotl32((x[8] + x[4]) & 0xFFFFFFFF, 13)
        x[0] ^= _rotl32((x[12] + x[8]) & 0xFFFFFFFF, 18)

        x[9] ^= _rotl32((x[5] + x[1]) & 0xFFFFFFFF, 7)
        x[13] ^= _rotl32((x[9] + x[5]) & 0xFFFFFFFF, 9)
        x[1] ^= _rotl32((x[13] + x[9]) & 0xFFFFFFFF, 13)
        x[5] ^= _rotl32((x[1] + x[13]) & 0xFFFFFFFF, 18)

        x[14] ^= _rotl32((x[10] + x[6]) & 0xFFFFFFFF, 7)
        x[2] ^= _rotl32((x[14] + x[10]) & 0xFFFFFFFF, 9)
        x[6] ^= _rotl32((x[2] + x[14]) & 0xFFFFFFFF, 13)
        x[10] ^= _rotl32((x[6] + x[2]) & 0xFFFFFFFF, 18)

        x[3] ^= _rotl32((x[15] + x[11]) & 0xFFFFFFFF, 7)
        x[7] ^= _rotl32((x[3] + x[15]) & 0xFFFFFFFF, 9)
        x[11] ^= _rotl32((x[7] + x[3]) & 0xFFFFFFFF, 13)
        x[15] ^= _rotl32((x[11] + x[7]) & 0xFFFFFFFF, 18)

        # Row rounds
        x[1] ^= _rotl32((x[0] + x[3]) & 0xFFFFFFFF, 7)
        x[2] ^= _rotl32((x[1] + x[0]) & 0xFFFFFFFF, 9)
        x[3] ^= _rotl32((x[2] + x[1]) & 0xFFFFFFFF, 13)
        x[0] ^= _rotl32((x[3] + x[2]) & 0xFFFFFFFF, 18)

        x[6] ^= _rotl32((x[5] + x[4]) & 0xFFFFFFFF, 7)
        x[7] ^= _rotl32((x[6] + x[5]) & 0xFFFFFFFF, 9)
        x[4] ^= _rotl32((x[7] + x[6]) & 0xFFFFFFFF, 13)
        x[5] ^= _rotl32((x[4] + x[7]) & 0xFFFFFFFF, 18)

        x[11] ^= _rotl32((x[10] + x[9]) & 0xFFFFFFFF, 7)
        x[8] ^= _rotl32((x[11] + x[10]) & 0xFFFFFFFF, 9)
        x[9] ^= _rotl32((x[8] + x[11]) & 0xFFFFFFFF, 13)
        x[10] ^= _rotl32((x[9] + x[8]) & 0xFFFFFFFF, 18)

        x[12] ^= _rotl32((x[15] + x[14]) & 0xFFFFFFFF, 7)
        x[13] ^= _rotl32((x[12] + x[15]) & 0xFFFFFFFF, 9)
        x[14] ^= _rotl32((x[13] + x[12]) & 0xFFFFFFFF, 13)
        x[15] ^= _rotl32((x[14] + x[13]) & 0xFFFFFFFF, 18)

    out = [(x[i] + state[i]) & 0xFFFFFFFF for i in range(16)]
    return struct.pack("<16I", *out)


def _salsa20_decrypt(data: bytes) -> Optional[bytes]:
    if len(data) < 296:
        return None
    oiv = data[0x40:0x44]
    iv1 = struct.unpack("<I", oiv)[0]
    iv2 = iv1 ^ 0xDEADBEAF
    nonce = struct.pack("<II", iv2, iv1)
    keystream = b"".join(_salsa20_block(GT7_KEY, nonce, c) for c in range(5))
    dec = bytes(data[i] ^ keystream[i] for i in range(296))
    magic = struct.unpack_from("<I", dec, 0)[0]
    if magic != 0x47375330:  # '0S7G'
        return None
    return dec


class GT7UDPReader:
    def __init__(self, ps_ip: str = "255.255.255.255") -> None:
        self._ps_ip = ps_ip
        self._sock: Optional[socket.socket] = None
        self._last_heartbeat = 0.0
        self._last_packet_time = 0.0
        self._last_pkt: Optional[bytes] = None
        self._lap_start_time = 0.0
        self._last_lap_count = -1
        self._lap_dist_m = 0.0
        self._known_track_len = 0.0
        self._track_fingerprint = ""
        self._partial_first_lap = False
        self._last_xz: Optional[tuple] = None

    def _ensure_socket(self) -> bool:
        if self._sock is not None:
            return True
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
            except OSError:
                pass
            sock.bind(("0.0.0.0", GT7_RECV_PORT))
            sock.setblocking(False)
            self._sock = sock
            return True
        except Exception:
            return False

    def close(self) -> None:
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def read(self):
        if not self._ensure_socket():
            return None

        now = time.time()
        # Send heartbeat every 8 seconds to discover PS5/PS4 on LAN
        if now - self._last_heartbeat >= 8.0:
            self._last_heartbeat = now
            try:
                self._sock.sendto(b"A", (self._ps_ip, GT7_SEND_PORT))
            except Exception:
                pass

        # Drain UDP buffer to get the latest packet
        latest = None
        try:
            while True:
                data, addr = self._sock.recvfrom(4096)
                if addr and addr[0]:
                    self._ps_ip = addr[0]  # Lock onto PlayStation IP once discovered
                dec = _salsa20_decrypt(data)
                if dec is not None:
                    latest = dec
                    self._last_packet_time = now
        except BlockingIOError:
            pass
        except Exception:
            pass

        if latest is not None:
            self._last_pkt = latest

        # Consider disconnected if no packet for > 3s
        if self._last_pkt is None or (now - self._last_packet_time) > 3.0:
            return None

        pkt = self._last_pkt
        from acc_reader import ACCSnapshot

        physics = SPageFilePhysics()
        graphics = SPageFileGraphic()
        static = SPageFileStatic()

        px, py, pz = struct.unpack_from("<fff", pkt, 0x04)
        rpm = struct.unpack_from("<f", pkt, 0x3C)[0]
        fuel = struct.unpack_from("<f", pkt, 0x44)[0]
        speed_ms = struct.unpack_from("<f", pkt, 0x4C)[0]
        t_fl, t_fr, t_rl, t_rr = struct.unpack_from("<ffff", pkt, 0x60)
        lap_count = struct.unpack_from("<h", pkt, 0x74)[0]
        last_lap_ms = struct.unpack_from("<i", pkt, 0x7C)[0]
        flags = struct.unpack_from("<H", pkt, 0x8E)[0]
        gear_byte = pkt[0x90]
        throttle_b = pkt[0x91]
        brake_b = pkt[0x92]
        car_id = struct.unpack_from("<i", pkt, 0x124)[0]

        on_track = bool(flags & 1) and not bool(flags & 4)
        paused = bool(flags & 2)
        gear_raw = gear_byte & 0x0F  # 0=R, 1..8=gears

        physics.speedKmh = max(0.0, speed_ms * 3.6)
        physics.rpms = max(0, int(rpm))
        physics.gear = 0 if gear_raw == 0 else gear_raw + 1
        physics.gas = throttle_b / 255.0
        physics.brake = brake_b / 255.0
        physics.fuel = max(0.0, fuel)
        physics.airTemp = 24.0
        physics.roadTemp = 30.0
        physics.tyreCoreTemperature[0] = t_fl
        physics.tyreCoreTemperature[1] = t_fr
        physics.tyreCoreTemperature[2] = t_rl
        physics.tyreCoreTemperature[3] = t_rr
        for i in range(4):
            physics.wheelPressure[i] = 0.0
            physics.tyreWear[i] = 1.0

        if lap_count != self._last_lap_count:
            first_packet = self._last_lap_count == -1
            if not first_packet and lap_count > self._last_lap_count > 0:
                # Start/finish line crossed: remember real lap length & fingerprint track from line position
                if self._lap_dist_m > 300.0:
                    self._known_track_len = self._lap_dist_m
                self._track_fingerprint = f"{int(round(px / 25.0))}_{int(round(pz / 25.0))}"
            self._last_lap_count = lap_count
            self._lap_start_time = now
            self._lap_dist_m = 0.0
            # Joined mid-lap (moving fast on first packet) => this first lap is partial and must not be saved
            self._partial_first_lap = bool(first_packet and speed_ms * 3.6 > 25.0)
            self._last_xz = (px, pz)

        # Integrate driven distance along the racing line (GT7 has no lap-distance channel)
        if self._last_xz is not None and on_track and not paused:
            step = math.hypot(px - self._last_xz[0], pz - self._last_xz[1])
            if step < 120.0:
                self._lap_dist_m += step
        self._last_xz = (px, pz)

        track_len = self._known_track_len if self._known_track_len > 300.0 else max(5000.0, self._lap_dist_m * 1.05)
        norm_pos = min(0.999, self._lap_dist_m / track_len)
        if self._partial_first_lap:
            norm_pos = max(norm_pos, 0.5)  # prevents recorder from treating a partial lap as clean

        if paused:
            graphics.status = 3
        elif on_track:
            graphics.status = 2
        else:
            graphics.status = 1
        graphics.isInPit = 0
        graphics.completedLaps = max(0, lap_count - 1) if lap_count > 0 else 0
        graphics.iCurrentTime = max(0, int((now - self._lap_start_time) * 1000.0)) if self._lap_start_time > 0 else 0
        graphics.iLastTime = max(0, last_lap_ms) if last_lap_ms > 0 else 0
        graphics.normalizedCarPosition = norm_pos
        graphics.isValidLap = 1
        graphics.carCoordinates[0][0] = px
        graphics.carCoordinates[0][1] = py
        graphics.carCoordinates[0][2] = pz

        static.smVersion = "GT7"
        static.track = f"GT7 Pista {self._track_fingerprint}" if self._track_fingerprint else "GT7 Circuit"
        static.carModel = f"GT7_Car_{car_id}" if car_id > 0 else "GT7 Car"
        static.trackSPlineLength = float(track_len)

        return ACCSnapshot(physics=physics, graphics=graphics, static=static)
