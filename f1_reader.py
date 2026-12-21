"""
UDP Telemetry reader for EA Sports F1 24 / F1 25 (PC, PS5 & Xbox).
Listens non-blocking on UDP port 20777 (F1 -> Settings -> Telemetry Settings ->
UDP Telemetry = ON, Port = 20777, Format = 2024 or 2025) and maps live telemetry
into ACCSnapshot so lap_recorder.py works seamlessly for ALL F1 tracks and cars.
"""

import socket
import struct
import time
from typing import Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic

F1_UDP_PORT = 20777

F1_TRACK_NAMES = {
    0: "Melbourne",
    1: "Paul Ricard",
    2: "Shanghai",
    3: "Bahrain",
    4: "Barcelona",
    5: "Monaco",
    6: "Montreal",
    7: "Silverstone",
    8: "Hockenheim",
    9: "Hungaroring",
    10: "Spa",
    11: "Monza",
    12: "Singapore",
    13: "Suzuka",
    14: "Abu Dhabi",
    15: "COTA",
    16: "Interlagos",
    17: "Red Bull Ring",
    18: "Sochi",
    19: "Mexico",
    20: "Baku",
    26: "Zandvoort",
    27: "Imola",
    28: "Portimao",
    29: "Jeddah",
    30: "Miami",
    31: "Las Vegas",
    32: "Lusail",
}


class F1UDPReader:
    def __init__(self, port: int = F1_UDP_PORT) -> None:
        self._port = port
        self._sock: Optional[socket.socket] = None
        self._last_packet_time = 0.0
        # Cached latest state across F1 UDP packet types
        self._px = 0.0
        self._py = 0.0
        self._pz = 0.0
        self._lat_g = 0.0
        self._long_g = 0.0
        self._speed_kmh = 0.0
        self._throttle = 0.0
        self._brake = 0.0
        self._steer = 0.0
        self._gear = 1
        self._rpm = 0
        self._tyre_temp = [85.0, 85.0, 85.0, 85.0]  # FL, FR, RL, RR
        self._tyre_psi = [23.0, 23.0, 21.0, 21.0]
        self._track_name = "F1 Circuit"
        self._track_len = 5000.0
        self._air_temp = 24.0
        self._road_temp = 32.0
        self._fuel = 10.0
        self._curr_lap_ms = 0
        self._last_lap_ms = 0
        self._lap_dist = 0.0
        self._completed_laps = 0
        self._in_pit = 0
        self._is_valid = 1
        self._session_type = 0  # AC_SESSION_TYPE: 0=Treino, 1=Classificação, 2=Corrida, 4=Time Attack

    def _ensure_socket(self) -> bool:
        if self._sock is not None:
            return True
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                # Required for Xbox One / Series S|X & PS5 when F1 Broadcast Mode is ON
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
        self._last_packet_time = 0.0
        if self._sock is not None:
            try:
                while True:
                    self._sock.recvfrom(4096)
            except Exception:
                pass

    def _process_packet(self, data: bytes) -> None:
        if len(data) < 29:
            return
        pkt_fmt = struct.unpack_from("<H", data, 0)[0]
        if pkt_fmt not in (2023, 2024, 2025, 2026):
            return
        # Ignore loopback packets emitted by BESTLAPS Sim 3D's own SimHub F1 24 UDP bridge!
        if struct.unpack_from("<Q", data, 7)[0] == 0x424553544C415053:
            return
        self._f1_year = pkt_fmt
        pkt_id = data[6]
        player_idx = data[27]
        if player_idx >= 22:
            return

        # Packet 0: Motion (each CarMotionData = 60 bytes)
        if pkt_id == 0 and len(data) >= 29 + (player_idx + 1) * 60:
            off = 29 + player_idx * 60
            self._px, self._py, self._pz = struct.unpack_from("<fff", data, off)
            self._lat_g, self._long_g = struct.unpack_from("<ff", data, off + 36)

        # Packet 1: Session
        elif pkt_id == 1 and len(data) >= 38:
            self._road_temp = float(struct.unpack_from("<b", data, 30)[0])
            self._air_temp = float(struct.unpack_from("<b", data, 31)[0])
            self._track_len = float(struct.unpack_from("<H", data, 33)[0]) or 5000.0
            raw_sess = data[35]
            if 5 <= raw_sess <= 14:
                self._session_type = 1  # Q1-Q3 / Short Q / OSQ / Sprint Shootout -> Classificação
            elif 15 <= raw_sess <= 17:
                self._session_type = 2  # Race / R2 / R3 -> Corrida
            elif raw_sess == 18:
                self._session_type = 4  # Time Trial -> Time Attack
            else:
                self._session_type = 0  # P1-P3 / Short P -> Treino
            track_id = struct.unpack_from("<b", data, 36)[0]
            self._track_name = F1_TRACK_NAMES.get(track_id, f"F1_Track_{track_id}")

        # Packet 2: Lap Data (F1 24/25 CarLapData = 57 bytes)
        elif pkt_id == 2 and len(data) >= 29 + (player_idx + 1) * 57:
            off = 29 + player_idx * 57
            self._last_lap_ms = struct.unpack_from("<I", data, off)[0]
            self._curr_lap_ms = struct.unpack_from("<I", data, off + 4)[0]
            self._lap_dist = max(0.0, struct.unpack_from("<f", data, off + 20)[0])
            lap_num = data[off + 33]
            self._completed_laps = max(0, lap_num - 1)
            self._in_pit = 1 if data[off + 34] > 0 else 0
            self._is_valid = 0 if data[off + 37] > 0 else 1

        # Packet 6: Car Telemetry (each CarTelemetryData = 60 bytes)
        elif pkt_id == 6 and len(data) >= 29 + (player_idx + 1) * 60:
            off = 29 + player_idx * 60
            self._speed_kmh = float(struct.unpack_from("<H", data, off)[0])
            self._throttle = struct.unpack_from("<f", data, off + 2)[0]
            self._steer = struct.unpack_from("<f", data, off + 6)[0]
            self._brake = struct.unpack_from("<f", data, off + 10)[0]
            gear_raw = struct.unpack_from("<b", data, off + 15)[0]
            self._gear = max(0, gear_raw + 1)
            self._rpm = struct.unpack_from("<H", data, off + 16)[0]
            # F1 tyre order: [RL, RR, FL, FR] -> ACC order: [FL, FR, RL, RR]
            t_rl, t_rr, t_fl, t_fr = struct.unpack_from("<BBBB", data, off + 34)
            self._tyre_temp = [float(t_fl), float(t_fr), float(t_rl), float(t_rr)]
            p_rl, p_rr, p_fl, p_fr = struct.unpack_from("<ffff", data, off + 40)
            self._tyre_psi = [p_fl, p_fr, p_rl, p_rr]
            # m_surfaceType[4] at offset +56 (0=Tarmac, 1=Rumble, 2=Concrete; 3..8=Rock/Gravel/Mud/Sand/Grass/Water)
            s_rl, s_rr, s_fl, s_fr = struct.unpack_from("<BBBB", data, off + 56)
            self._tyres_out = sum(1 for s in (s_fl, s_fr, s_rl, s_rr) if s in (3, 4, 5, 6, 7, 8))

        # Packet 7: Car Status (each CarStatusData = 55 bytes)
        elif pkt_id == 7 and len(data) >= 29 + (player_idx + 1) * 55:
            off = 29 + player_idx * 55
            self._fuel = max(0.0, struct.unpack_from("<f", data, off + 5)[0])

    def read(self):
        if not self._ensure_socket():
            return None

        now = time.time()
        try:
            while True:
                data, _ = self._sock.recvfrom(4096)
                self._process_packet(data)
                self._last_packet_time = now
        except BlockingIOError:
            pass
        except Exception:
            pass

        if self._last_packet_time == 0.0 or (now - self._last_packet_time) > 3.0:
            return None

        from acc_reader import ACCSnapshot

        physics = SPageFilePhysics()
        graphics = SPageFileGraphic()
        static = SPageFileStatic()

        physics.speedKmh = self._speed_kmh
        physics.rpms = self._rpm
        physics.gear = self._gear
        physics.gas = max(0.0, min(1.0, self._throttle))
        physics.brake = max(0.0, min(1.0, self._brake))
        physics.steerAngle = max(-1.0, min(1.0, self._steer))
        physics.accG[0] = self._lat_g
        physics.accG[2] = self._long_g
        physics.fuel = self._fuel
        physics.airTemp = self._air_temp
        physics.roadTemp = self._road_temp
        physics.numberOfTyresOut = int(getattr(self, "_tyres_out", 0))
        for i in range(4):
            physics.tyreCoreTemperature[i] = self._tyre_temp[i]
            physics.wheelPressure[i] = self._tyre_psi[i]
            physics.tyreWear[i] = 1.0

        graphics.status = 2
        graphics.session = self._session_type
        graphics.isInPit = self._in_pit
        graphics.completedLaps = self._completed_laps
        graphics.iCurrentTime = self._curr_lap_ms
        graphics.iLastTime = self._last_lap_ms
        graphics.distanceTraveled = self._lap_dist
        graphics.normalizedCarPosition = max(0.0, min(1.0, self._lap_dist / max(1.0, self._track_len)))
        graphics.isValidLap = self._is_valid
        graphics.carCoordinates[0][0] = self._px
        graphics.carCoordinates[0][1] = self._py
        graphics.carCoordinates[0][2] = self._pz

        f1_yr = getattr(self, "_f1_year", 2024) % 100
        static.smVersion = f"F1 {f1_yr}"
        static.track = self._track_name[:32]
        static.carModel = f"F1 {f1_yr} Car"
        static.trackSPlineLength = self._track_len

        return ACCSnapshot(physics=physics, graphics=graphics, static=static)
