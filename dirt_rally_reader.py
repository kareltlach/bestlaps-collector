"""
UDP Telemetry reader for DiRT Rally & DiRT Rally 2.0 (Codemasters Ego Engine).
Listens non-blocking on UDP port 20778 (dedicated DiRT port - zero conflict with F1 24/25 on 20777)
and optionally decodes 264-byte Codemasters extradata="3" packets (66 little-endian floats).
Maps live rally stage telemetry into ACCSnapshot so lap_recorder.py works seamlessly
for ALL DiRT Rally and DiRT Rally 2.0 stages and cars.
"""

import ctypes
import os
import re
import socket
import struct
import time
from dataclasses import dataclass
from typing import Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic

DIRT_UDP_PORT = 20778
DIRT_PACKET_SIZE = 264  # 66 little-endian floats (extradata="3")


@dataclass
class _DiRTSnapshot:
    physics: SPageFilePhysics
    graphics: SPageFileGraphic
    static: SPageFileStatic


# Complete DiRT Rally & DiRT Rally 2.0 stage catalog keyed by approximate stage length (meters)
# Covers all iconic rally locations: Monte Carlo, Greece, Wales, Finland, Sweden, Germany,
# Pikes Peak, Argentina, Australia, New Zealand, Spain, USA, Poland, Scotland & Rallycross.
DIRT_STAGE_BY_LENGTH: list[tuple[int, str]] = [
    # Monte Carlo
    (10900, "Monte Carlo · Col de Turini Sprint"),
    (9900, "Monte Carlo · Vallée Descendante"),
    (6600, "Monte Carlo · Pra d'Alart"),
    (4900, "Monte Carlo · Gordolon Courte Montée"),
    (3950, "Monte Carlo · Route de Turini"),
    # Wales (Powys)
    (11400, "Wales · Sweet Lamb"),
    (10200, "Wales · Bronfelen"),
    (6100, "Wales · Pant Mawr"),
    (5200, "Wales · River Severn Valley"),
    (4700, "Wales · Bidno Moorland"),
    # Greece (Argolis)
    (10700, "Greece · Fourketa Kourva"),
    (9600, "Greece · Kathodo Leontiou"),
    (5900, "Greece · Anodou Farmakas"),
    (4800, "Greece · Perasma Platani"),
    # Finland (Jämsä)
    (15500, "Finland · Oksala"),
    (11900, "Finland · Kakaristo"),
    (8100, "Finland · Kontinjärvi"),
    (6500, "Finland · Kotajärvi"),
    (5600, "Finland · Pitkäjärvi"),
    # Sweden (Värmland)
    (12100, "Sweden · Hamra"),
    (10400, "Sweden · Ransbysäter"),
    (7100, "Sweden · Norraskoga"),
    (5300, "Sweden · Älgsjön"),
    # Germany (Baumholder)
    (11700, "Germany · Oberstein"),
    (10800, "Germany · Hammerstein"),
    (6800, "Germany · Frauenberg"),
    (5400, "Germany · Kreuzungsring"),
    # Pikes Peak (DiRT Rally 1)
    (19990, "Pikes Peak · Full Course"),
    (7400, "Pikes Peak · Sector 1"),
    (6400, "Pikes Peak · Sector 2"),
    (6200, "Pikes Peak · Sector 3"),
    # Argentina (Catamarca)
    (8300, "Argentina · Las Juntas"),
    (7600, "Argentina · Valle de los Puentes"),
    (5100, "Argentina · El Rodeo"),
    (4400, "Argentina · Camino a La Puerta"),
    # Australia (Monaro)
    (12500, "Australia · Mount Kaye Pass"),
    (9500, "Australia · Taylor Farm Sprint"),
    (6700, "Australia · Bondi Forest"),
    (5500, "Australia · Rockton Plains"),
    # New Zealand (Hawkes Bay)
    (16000, "New Zealand · Te Awanga Forward"),
    (11500, "New Zealand · Waimarama Point"),
    (7200, "New Zealand · Ocean Beach"),
    (5800, "New Zealand · Elsthorpe Sprint"),
    # Spain (Ribadelles)
    (14400, "Spain · Comienzo de Bellriu"),
    (10100, "Spain · Centenera"),
    (6900, "Spain · Ascenso por Valle el Gualet"),
    (5700, "Spain · Viñedos dentro del Valle"),
    # USA (New England)
    (12800, "USA · Beaver Creek Trail"),
    (9200, "USA · Hancock Creek Burst"),
    (6300, "USA · North Fork Pass"),
    (5000, "USA · Fuller Mountain Ascent"),
    # Poland (Łęczna County)
    (16500, "Poland · Czarny Las"),
    (12300, "Poland · Zaróbka"),
    (7900, "Poland · Marynka"),
    (6000, "Poland · Jagodno"),
    # Scotland (Perth & Kinross)
    (12900, "Scotland · Newhouse Bridge"),
    (9800, "Scotland · South Morningside"),
    (6650, "Scotland · Annbank Station"),
    (5250, "Scotland · Old Butterstone Muir"),
    # Rallycross circuits (short laps)
    (1350, "Rallycross · Hell / Holjes / Lydden"),
    (1150, "Rallycross · Circuit"),
]


def _match_stage_name(track_length_m: float) -> str:
    if track_length_m <= 100:
        return "Rally Stage"
    best_name = f"Rally Stage ({int(round(track_length_m))}m)"
    best_diff = 140.0  # match within ±140m
    for length_m, name in DIRT_STAGE_BY_LENGTH:
        diff = abs(track_length_m - length_m)
        if diff < best_diff:
            best_diff = diff
            best_name = name
    return best_name


def _infer_rally_car(max_rpm: float, max_gears: int) -> str:
    """Infers the DiRT Rally / 2.0 car class from max RPM & gearbox count."""
    if max_gears >= 6 and max_rpm >= 8200:
        return "WRC / R5 Rally Car"
    if max_gears >= 6 and max_rpm >= 7200:
        return "Rallycross Supercar / 2000cc"
    if max_gears == 5 and max_rpm >= 8500:
        return "Group B 4WD"
    if max_gears == 5 and max_rpm >= 7500:
        return "Group A / RGT"
    if max_gears <= 4:
        return "Historic H1/H2 Rally"
    return "Rally Car"


def _detect_running_dirt_game() -> str:
    """Detects whether DiRT Rally 2.0 or DiRT Rally (1) is running on Windows."""
    try:
        import subprocess

        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq dirtrally2.exe", "/NH"],
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
            timeout=0.5,
        ).decode("utf-8", errors="ignore").lower()
        if "dirtrally2.exe" in out:
            return "DiRT Rally 2.0"
    except Exception:
        pass
    try:
        import subprocess

        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq drt.exe", "/NH"],
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000,
            timeout=0.5,
        ).decode("utf-8", errors="ignore").lower()
        if "drt.exe" in out:
            return "DiRT Rally"
    except Exception:
        pass
    return "DiRT Rally 2.0"


def _get_documents_dirs() -> list[str]:
    """Returns candidate Windows/OneDrive Documents\\My Games directories."""
    dirs: list[str] = []
    # 1. Exact Windows Shell Documents folder (handles OneDrive & custom folder redirection)
    if os.name == "nt":
        try:
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                dirs.append(os.path.join(buf.value, "My Games"))
        except Exception:
            pass
    home = os.path.expanduser("~")
    for cand in (
        os.path.join(home, "Documents", "My Games"),
        os.path.join(home, "OneDrive", "Documents", "My Games"),
    ):
        if cand not in dirs:
            dirs.append(cand)
    return dirs


def ensure_dirt_rally_udp_config(port: int = DIRT_UDP_PORT) -> None:
    """
    Non-destructively enables Codemasters UDP telemetry (extradata="3") in
    DiRT Rally and DiRT Rally 2.0 hardware_settings_config.xml if installed
    (including OneDrive-redirected Documents folders).
    """
    for docs in _get_documents_dirs():
        for folder in ("DiRT Rally", "DiRT Rally 2.0"):
            cfg_path = os.path.join(docs, folder, "hardwaresettings", "hardware_settings_config.xml")
            if not os.path.isfile(cfg_path):
                continue
            try:
                with open(cfg_path, "r", encoding="utf-8", errors="ignore") as f:
                    xml = f.read()
                if f'port="{port}"' in xml and 'extradata="3"' in xml and 'enabled="true"' in xml:
                    continue
                udp_tag = f'<udp enabled="true" extradata="3" ip="127.0.0.1" port="{port}" delay="1" />'
                if "<udp " in xml:
                    xml = re.sub(r"<udp\b[^>]*/?>", udp_tag, xml, count=1)
                elif "</motion_platform>" in xml:
                    xml = xml.replace("</motion_platform>", f"    {udp_tag}\n  </motion_platform>", 1)
                else:
                    continue
                with open(cfg_path, "w", encoding="utf-8") as f:
                    f.write(xml)
            except Exception:
                pass


class DiRTRallyUDPReader:
    def __init__(self, port: int = DIRT_UDP_PORT) -> None:
        self._port = port
        self._sock: Optional[socket.socket] = None
        self._last_packet_time = 0.0
        self._last_snapshot: Optional[_DiRTSnapshot] = None
        self._packet_id = 0
        self._game_name = "DiRT Rally 2.0"
        self._last_proc_check = 0.0
        self._completed_stages = 0
        self._last_stage_time_ms = 0
        self._prev_stage_time_s = 0.0
        self._prev_dist_m = 0.0
        self._prev_norm_pos = 0.0
        self._s1_ms = 0
        self._s2_ms = 0
        self._config_checked = False

    def _ensure_socket(self) -> bool:
        if not self._config_checked:
            self._config_checked = True
            ensure_dirt_rally_udp_config(self._port)
        if self._sock is not None:
            return True
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
            except OSError:
                pass
            s.bind(("0.0.0.0", self._port))
            s.setblocking(False)
            self._sock = s
            return True
        except OSError:
            return False

    def read(self) -> Optional[_DiRTSnapshot]:
        if not self._ensure_socket() or self._sock is None:
            return None

        latest_data: Optional[bytes] = None
        for _ in range(32):
            try:
                data, _ = self._sock.recvfrom(1024)
                # Accept extradata="0"/"1"/"2"/"3" (>= 148 bytes / 37 floats) and pad to 264 bytes
                if len(data) >= 148:
                    latest_data = data[:DIRT_PACKET_SIZE].ljust(DIRT_PACKET_SIZE, b"\x00")
            except BlockingIOError:
                break
            except OSError:
                break

        now = time.monotonic()
        if latest_data is None:
            if self._last_snapshot is not None and (now - self._last_packet_time) <= 2.5:
                return self._last_snapshot
            self._last_snapshot = None
            return None

        self._last_packet_time = now
        if now - self._last_proc_check > 5.0:
            self._last_proc_check = now
            self._game_name = _detect_running_dirt_game()

        vals = struct.unpack("<66f", latest_data)

        # Standard Codemasters DiRT Rally / 2.0 extradata="3" layout:
        # 0: total_time, 1: lap/stage_time, 2: distance_m, 3: progress (0..1)
        # 4,5,6: pos X, Y, Z | 7: speed_ms | 8,9,10: vel X,Y,Z
        # 17,18,19,20: susp_pos RL, RR, FL, FR
        # 21,22,23,24: susp_vel RL, RR, FL, FR
        # 25,26,27,28: wheel_speed RL, RR, FL, FR
        # 29: throttle (0..1), 30: steer (-1..1), 31: brake (0..1), 32: clutch (0..1)
        # 33: gear (0=N, 1..8, 10=R), 34: g_lat, 35: g_lon
        # 36: current_lap, 37: rpm (x10), 51,52,53,54: brake_temp RL, RR, FL, FR
        # 59: completed_laps, 60: total_laps, 61: track_length_m
        # 62: last_lap_time_s, 63: max_rpm (x10), 64: idle_rpm (x10), 65: max_gears
        stage_time_s = max(0.0, float(vals[1]))
        dist_m = max(0.0, float(vals[2]))
        progress = max(0.0, min(1.0, float(vals[3])))
        pos_x = float(vals[4])
        pos_y = float(vals[5])
        pos_z = float(vals[6])
        speed_kmh = max(0.0, float(vals[7]) * 3.6)

        susp_rl, susp_rr, susp_fl, susp_fr = vals[17], vals[18], vals[19], vals[20]
        ws_rl, ws_rr, ws_fl, ws_fr = vals[25], vals[26], vals[27], vals[28]

        throttle = max(0.0, min(1.0, float(vals[29])))
        steer = max(-1.0, min(1.0, float(vals[30])))
        brake = max(0.0, min(1.0, float(vals[31])))
        clutch = max(0.0, min(1.0, float(vals[32])))

        raw_gear = int(round(vals[33]))
        if raw_gear == 10 or raw_gear < 0:
            acc_gear = 0  # Reverse
        elif raw_gear == 0:
            acc_gear = 1  # Neutral
        else:
            acc_gear = raw_gear + 1  # ACC gear encoding: 2=1st, 3=2nd, ...

        g_lat = float(vals[34])
        g_lon = float(vals[35])
        rpm = int(max(0.0, float(vals[37]) * 10.0))
        max_rpm = int(max(6000.0, float(vals[63]) * 10.0))
        max_gears = int(max(4, min(8, round(vals[65]))))

        bt_rl, bt_rr, bt_fl, bt_fr = vals[51], vals[52], vals[53], vals[54]
        track_len = max(100.0, float(vals[61]))
        last_lap_s = max(0.0, float(vals[62]))

        # Detect stage completion (point-to-point progress wrap or completed_laps increment)
        stage_time_ms = int(round(stage_time_s * 1000.0))
        if (
            (self._prev_norm_pos > 0.85 and progress < 0.15 and self._prev_stage_time_s > 10.0)
            or (last_lap_s > 5.0 and int(round(last_lap_s * 1000.0)) != self._last_stage_time_ms)
        ):
            self._completed_stages += 1
            self._last_stage_time_ms = (
                int(round(last_lap_s * 1000.0))
                if last_lap_s > 5.0
                else int(round(self._prev_stage_time_s * 1000.0))
            )
            self._s1_ms = 0
            self._s2_ms = 0

        if progress >= 0.33 and self._s1_ms == 0 and stage_time_ms > 0:
            self._s1_ms = stage_time_ms
        if progress >= 0.66 and self._s2_ms == 0 and stage_time_ms > self._s1_ms:
            self._s2_ms = stage_time_ms - self._s1_ms

        self._prev_stage_time_s = stage_time_s
        self._prev_dist_m = dist_m
        self._prev_norm_pos = progress
        self._packet_id += 1

        physics = SPageFilePhysics()
        physics.packetId = self._packet_id
        physics.gas = throttle
        physics.brake = brake
        physics.clutch = clutch
        physics.steerAngle = steer
        physics.speedKmh = speed_kmh
        physics.rpms = rpm
        physics.gear = acc_gear
        physics.accG[0] = g_lat
        physics.accG[1] = 0.0
        physics.accG[2] = g_lon
        physics.suspensionTravel[0] = susp_fl
        physics.suspensionTravel[1] = susp_fr
        physics.suspensionTravel[2] = susp_rl
        physics.suspensionTravel[3] = susp_rr
        physics.wheelAngularSpeed[0] = ws_fl
        physics.wheelAngularSpeed[1] = ws_fr
        physics.wheelAngularSpeed[2] = ws_rl
        physics.wheelAngularSpeed[3] = ws_rr
        physics.brakeTemp[0] = bt_fl
        physics.brakeTemp[1] = bt_fr
        physics.brakeTemp[2] = bt_rl
        physics.brakeTemp[3] = bt_rr
        physics.airTemp = 18.0
        physics.roadTemp = 22.0

        graphics = SPageFileGraphic()
        graphics.packetId = self._packet_id
        graphics.status = 2  # AC_LIVE
        graphics.session = 0  # Practice / Rally Stage
        graphics.completedLaps = self._completed_stages
        graphics.iCurrentTime = stage_time_ms
        graphics.iLastTime = self._last_stage_time_ms
        graphics.normalizedCarPosition = progress
        graphics.distanceTraveled = dist_m
        graphics.isValidLap = 1
        graphics.carCoordinates[0][0] = pos_x
        graphics.carCoordinates[0][1] = pos_y
        graphics.carCoordinates[0][2] = pos_z
        graphics.currentSectorIndex = 0 if progress < 0.33 else (1 if progress < 0.66 else 2)
        if graphics.currentSectorIndex == 1 and self._s1_ms > 0:
            graphics.lastSectorTime = self._s1_ms
        elif graphics.currentSectorIndex == 2 and self._s2_ms > 0:
            graphics.lastSectorTime = self._s2_ms

        static = SPageFileStatic()
        static.track = _match_stage_name(track_len)
        static.carModel = _infer_rally_car(max_rpm, max_gears)
        static.playerName = "Driver"
        static.trackSPlineLength = track_len
        static.maxRpm = max_rpm
        static.smVersion = self._game_name  # "DiRT Rally" or "DiRT Rally 2.0"

        snap = _DiRTSnapshot(physics=physics, graphics=graphics, static=static)
        self._last_snapshot = snap
        return snap
