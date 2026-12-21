"""
UDP Telemetry reader for Forza Motorsport (PC & Xbox) - Dash format (311/331 bytes).
Listens non-blocking on UDP port 5300 (configure Forza -> Settings -> Gameplay & HUD ->
Data Out = ON, IP = your PC IP, Port = 5300, Format = Dash) and maps live telemetry
into ACCSnapshot so lap_recorder.py works seamlessly for ALL Forza tracks and cars.
"""

import math
import socket
import struct
import subprocess
import time
from typing import Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic
from forza_db import get_forza_car_name, get_forza_track_name

FORZA_UDP_PORT = 5300


class ForzaUDPReader:
    def __init__(self, port: int = FORZA_UDP_PORT) -> None:
        self._port = port
        self._sock: Optional[socket.socket] = None
        self._last_pkt: Optional[bytes] = None
        self._last_packet_time = 0.0
        self._last_lap_num = -1
        self._last_track_ordinal = -1
        self._lap_start_dist = 0.0
        self._known_track_len = 0.0
        self._partial_first_lap = False
        self._horizon_version = "FH5/6"
        self._last_ver_check = 0.0

    def _detect_horizon_version(self) -> str:
        now = time.time()
        if now - self._last_ver_check < 10.0:
            return self._horizon_version
        self._last_ver_check = now
        try:
            out = subprocess.check_output(
                ["tasklist", "/NH"],
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
                text=True,
            ).lower()
            if "forzahorizon6" in out:
                self._horizon_version = "FH6"
            elif "forzahorizon5" in out:
                self._horizon_version = "FH5"
            elif "forzahorizon4" in out:
                self._horizon_version = "FH4"
            else:
                self._horizon_version = "FH5/6"
        except Exception:
            pass
        return self._horizon_version

    def _ensure_socket(self) -> bool:
        if self._sock is not None:
            return True
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
            except Exception:
                pass
            sock.bind(("0.0.0.0", self._port))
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

    def clear_buffer(self) -> None:
        self._last_pkt = None
        self._last_packet_time = 0.0
        if self._sock is not None:
            try:
                while True:
                    self._sock.recvfrom(2048)
            except Exception:
                pass

    def read(self):
        if not self._ensure_socket():
            return None

        now = time.time()
        latest = None
        try:
            while True:
                data, _ = self._sock.recvfrom(2048)
                if len(data) >= 232:
                    # Never hijack loopback packets emitted by BESTLAPS Sim 3D's own SimHub UDP bridge!
                    if struct.unpack_from("<i", data, 212)[0] in (999, 999001):
                        continue
                    latest = data
                    self._last_packet_time = now
        except BlockingIOError:
            pass
        except Exception:
            pass

        if latest is not None:
            self._last_pkt = latest

        if self._last_pkt is None or (now - self._last_packet_time) > 3.0:
            return None

        pkt = self._last_pkt
        is_race_on = struct.unpack_from("<i", pkt, 0)[0]

        from acc_reader import ACCSnapshot

        physics = SPageFilePhysics()
        graphics = SPageFileGraphic()
        static = SPageFileStatic()

        engine_max_rpm = struct.unpack_from("<f", pkt, 8)[0]
        rpm = struct.unpack_from("<f", pkt, 16)[0]
        acc_x, acc_y, acc_z = struct.unpack_from("<fff", pkt, 20)
        vel_x, vel_y, vel_z = struct.unpack_from("<fff", pkt, 32)
        # TireNormalizedSlipRatio FL/FR/RL/RR (bytes 84..100): > 1.0 means wheel is slipping/locking
        slip_fl, slip_fr, slip_rl, slip_rr = struct.unpack_from("<ffff", pkt, 84)
        max_slip = max(abs(slip_fl), abs(slip_fr), abs(slip_rl), abs(slip_rr))
        car_ordinal = struct.unpack_from("<i", pkt, 212)[0]

        # Forza packet formats:
        # - Sled: 232 bytes (no Dash section)
        # - Forza Motorsport 7 / 2023 Dash: 311 / 331 bytes (Dash starts at 232)
        # - Forza Horizon 4 / 5 / 6 Dash: 324+ bytes (12-byte Horizon header -> Dash starts at 244)
        pkt_len = len(pkt)
        has_dash = pkt_len >= 311
        is_horizon = pkt_len == 324 or pkt_len > 331
        d = 244 if is_horizon else 232

        if has_dash and pkt_len >= d + 77:
            px, py, pz = struct.unpack_from("<fff", pkt, d)
            speed_ms = struct.unpack_from("<f", pkt, d + 12)[0]
            t_fl, t_fr, t_rl, t_rr = struct.unpack_from("<ffff", pkt, d + 24)  # Fahrenheit
            fuel = struct.unpack_from("<f", pkt, d + 44)[0]
            dist_traveled = struct.unpack_from("<f", pkt, d + 48)[0]
            last_lap_s = struct.unpack_from("<f", pkt, d + 56)[0]
            curr_lap_s = struct.unpack_from("<f", pkt, d + 60)[0]
            lap_num = struct.unpack_from("<H", pkt, d + 68)[0]
            race_pos = pkt[d + 70]
            accel_b = pkt[d + 71]
            brake_b = pkt[d + 72]
            gear_b = pkt[d + 75]
            steer_b = struct.unpack_from("<b", pkt, d + 76)[0]
        else:
            # Sled-only fallback (232 bytes): derive speed from 3D velocity vector
            px, py, pz = 0.0, 0.0, 0.0
            speed_ms = math.sqrt(vel_x * vel_x + vel_y * vel_y + vel_z * vel_z)
            t_fl = t_fr = t_rl = t_rr = 32.0
            fuel = 1.0
            dist_traveled = 0.0
            last_lap_s = 0.0
            curr_lap_s = 0.0
            lap_num = 0
            race_pos = 0
            accel_b = 0
            brake_b = 0
            gear_b = 1
            steer_b = 0

        track_ordinal = struct.unpack_from("<i", pkt, 324)[0] if (not is_horizon and pkt_len >= 328) else 0

        if is_race_on == 0:
            # Paused / menu: return PAUSE status (3) instead of None so collector never stalls 2s
            graphics.status = 3
            graphics.isInPit = 0
            graphics.completedLaps = max(0, int(lap_num))
            static.smVersion = self._detect_horizon_version() if is_horizon else "Forza"
            static.track = get_forza_track_name(track_ordinal, is_horizon)[:32]
            static.carModel = get_forza_car_name(car_ordinal)[:32]
            static.trackSPlineLength = float(self._known_track_len if self._known_track_len > 300.0 else 5000.0)
            return ACCSnapshot(physics=physics, graphics=graphics, static=static)

        physics.speedKmh = max(0.0, speed_ms * 3.6)
        physics.rpms = max(0, int(rpm))
        # Forza gear: 0=R, 1=1st... -> ACC convention: 0=R, 1=N, 2=1st...
        physics.gear = 0 if gear_b == 0 else gear_b + 1
        physics.gas = accel_b / 255.0
        physics.brake = brake_b / 255.0
        physics.steerAngle = max(-1.0, min(1.0, steer_b / 127.0))
        # Derive ABS / TC intervention from real wheel slip ratios while braking / accelerating
        physics.abs = 1.0 if (physics.brake > 0.2 and max_slip > 0.85) else 0.0
        physics.tc = 1.0 if (physics.gas > 0.3 and max_slip > 0.90) else 0.0
        physics.accG[0] = acc_x / 9.80665
        physics.accG[1] = acc_y / 9.80665
        physics.accG[2] = acc_z / 9.80665
        physics.fuel = max(0.0, fuel * 100.0)
        physics.airTemp = 24.0
        physics.roadTemp = 30.0

        # Fahrenheit -> Celsius
        for i, tf in enumerate((t_fl, t_fr, t_rl, t_rr)):
            physics.tyreCoreTemperature[i] = max(0.0, (tf - 32.0) * 5.0 / 9.0)
            physics.wheelPressure[i] = 0.0
            physics.tyreWear[i] = 1.0

        # Reset track length & start distance when switching tracks or restarting a race
        if track_ordinal > 0 and track_ordinal != self._last_track_ordinal:
            self._last_track_ordinal = track_ordinal
            self._known_track_len = 0.0
            self._last_lap_num = -1
            self._lap_start_dist = dist_traveled
            self._partial_first_lap = False

        if dist_traveled < self._lap_start_dist - 10.0 or (is_horizon and curr_lap_s <= 0.0):
            # New race / rewind / Freeroam before race start: keep lap start anchored cleanly
            self._lap_start_dist = dist_traveled
            if is_horizon and curr_lap_s <= 0.0:
                self._known_track_len = 0.0
                self._partial_first_lap = False

        # Per-lap distance from Forza's cumulative DistanceTraveled (no lap-distance channel in Data Out)
        first_packet = self._last_lap_num == -1
        if lap_num != self._last_lap_num:
            if not first_packet and lap_num > self._last_lap_num and not self._partial_first_lap:
                lap_len = dist_traveled - self._lap_start_dist
                if lap_len > 300.0:
                    self._known_track_len = lap_len
            elif not first_packet and lap_num < self._last_lap_num:
                # Race restarted: reset lap start distance
                self._known_track_len = 0.0
            self._last_lap_num = lap_num
            self._lap_start_dist = dist_traveled
            self._partial_first_lap = bool(first_packet and speed_ms * 3.6 > 25.0)
        lap_dist_m = max(0.0, dist_traveled - self._lap_start_dist)
        base_len = self._known_track_len if self._known_track_len > 300.0 else 5000.0
        # Never clamp norm_pos early if the current lap exceeds base_len
        track_len = max(base_len, lap_dist_m * 1.02)
        norm_pos = min(0.999, lap_dist_m / track_len)
        if self._partial_first_lap:
            norm_pos = max(norm_pos, 0.5)  # joined mid-lap: never record a partial lap

        graphics.status = 2
        graphics.isInPit = 0
        # Session type: 2=Corrida when in an active race (race_pos > 0 or curr_lap_s > 0), 0=Treino in Freeroam
        graphics.session = 2 if race_pos > 0 else 0
        graphics.completedLaps = max(0, int(lap_num))
        graphics.iCurrentTime = max(0, int(curr_lap_s * 1000.0)) if curr_lap_s > 0 else 0
        graphics.iLastTime = max(0, int(last_lap_s * 1000.0)) if last_lap_s > 0 else 0
        graphics.distanceTraveled = max(0.0, dist_traveled)
        graphics.normalizedCarPosition = norm_pos
        graphics.isValidLap = 1
        graphics.carCoordinates[0][0] = px
        graphics.carCoordinates[0][1] = py
        graphics.carCoordinates[0][2] = pz

        static.smVersion = self._detect_horizon_version() if is_horizon else "Forza"
        static.track = get_forza_track_name(track_ordinal, is_horizon)[:32]
        static.carModel = get_forza_car_name(car_ordinal)[:32]
        static.trackSPlineLength = float(track_len)
        static.maxRpm = int(engine_max_rpm) if engine_max_rpm > 2000 else 8500

        return ACCSnapshot(physics=physics, graphics=graphics, static=static)
