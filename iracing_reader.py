"""
Windows Shared Memory reader for iRacing (IRSDK).
Reads Local\\IRSDKMemMapFileName via Win32 OpenFileMappingW(FILE_MAP_READ)
and maps live telemetry + YAML SessionInfo into ACCSnapshot so lap_recorder.py
works seamlessly for ALL iRacing tracks and cars.
"""

import ctypes
from ctypes import wintypes
import math
import re
import struct
from typing import Dict, Optional, Tuple

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic

FILE_MAP_READ = 0x0004
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenFileMappingW.restype = wintypes.HANDLE
kernel32.MapViewOfFile.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_size_t,
]
kernel32.MapViewOfFile.restype = ctypes.c_void_p
kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
kernel32.UnmapViewOfFile.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

# IRSDK var types
IRSDK_CHAR = 0
IRSDK_BOOL = 1
IRSDK_INT = 2
IRSDK_BITFIELD = 3
IRSDK_FLOAT = 4
IRSDK_DOUBLE = 5

_TYPE_FMT = {
    IRSDK_CHAR: ("c", 1),
    IRSDK_BOOL: ("?", 1),
    IRSDK_INT: ("i", 4),
    IRSDK_BITFIELD: ("I", 4),
    IRSDK_FLOAT: ("f", 4),
    IRSDK_DOUBLE: ("d", 8),
}


class iRacingSharedMemoryReader:
    MEMMAP_NAME = "Local\\IRSDKMemMapFileName"

    def __init__(self) -> None:
        self._handle: Optional[int] = None
        self._view: Optional[int] = None
        self._session_update: int = -1
        self._var_headers: Dict[str, Tuple[int, int, int]] = {}  # name -> (type, offset, count)
        self._var_header_sig: Tuple[int, int] = (-1, -1)
        self._track_name: str = "iRacing Track"
        self._car_name: str = "iRacing Car"
        self._track_length: float = 5000.0
        self._max_rpm: int = 8500
        self._session_types: Dict[int, int] = {}  # SessionNum -> AC_SESSION_TYPE (0=Treino, 1=Classificação, 2=Corrida, 4=Time Attack)
        self._origin_lat: Optional[float] = None
        self._origin_lon: Optional[float] = None
        self._last_wx: float = 0.0
        self._last_wz: float = 0.0
        self._last_lat: float = 0.0
        self._last_lon: float = 0.0
        self._last_tick: int = -1
        self._last_valid_pct: float = 0.0
        self._tracked_lap: int = -1
        self._lap_invalidated: bool = False
        self._last_incidents: int = -1
        self._last_track: str = ""

    def _open(self) -> bool:
        if self._view:
            return True
        handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, self.MEMMAP_NAME)
        if not handle:
            return False
        # Map entire shared memory region (0 = map whole file mapping)
        view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, 0)
        if not view:
            kernel32.CloseHandle(handle)
            return False
        self._handle = handle
        self._view = view
        return True

    def close(self) -> None:
        if self._view:
            kernel32.UnmapViewOfFile(self._view)
            self._view = None
        if self._handle:
            kernel32.CloseHandle(self._handle)
            self._handle = None
        self._session_update = -1
        self._var_headers.clear()
        self._var_header_sig = (-1, -1)

    def _read_bytes(self, offset: int, size: int) -> bytes:
        return ctypes.string_at(self._view + offset, size)

    def _parse_var_headers(self, num_vars: int, var_header_offset: int) -> None:
        self._var_headers.clear()
        if num_vars <= 0 or num_vars > 2048:
            return
        raw = self._read_bytes(var_header_offset, num_vars * 144)
        for i in range(num_vars):
            base = i * 144
            vtype, voffset, vcount = struct.unpack_from("<iii", raw, base)
            name_raw = raw[base + 16 : base + 48]
            name = name_raw.split(b"\x00", 1)[0].decode("latin-1", errors="ignore")
            if name:
                self._var_headers[name] = (vtype, voffset, vcount)

    def _parse_session_info(self, offset: int, length: int) -> None:
        if length <= 0 or length > 4_000_000:
            return
        try:
            yaml_str = self._read_bytes(offset, length).split(b"\x00", 1)[0].decode("latin-1", errors="ignore")
        except Exception:
            return

        m_track = re.search(r"TrackDisplayName:[ \t]*([^\r\n]+)", yaml_str)
        if m_track:
            track_base = m_track.group(1).strip().strip("'\"")
            m_cfg = re.search(r"TrackConfigName:[ \t]*([^\r\n]+)", yaml_str)
            cfg_name = m_cfg.group(1).strip().strip("'\"") if m_cfg else ""
            if cfg_name and cfg_name.lower() not in track_base.lower() and cfg_name.lower() != "null":
                self._track_name = f"{track_base} - {cfg_name}"
            else:
                self._track_name = track_base

        m_len = re.search(r"TrackLength(?:Official)?:\s*['\"]?([0-9.]+)\s*(km|mi)", yaml_str, re.IGNORECASE)
        if m_len:
            try:
                val = float(m_len.group(1))
                unit = m_len.group(2).lower()
                self._track_length = val * (1609.344 if unit == "mi" else 1000.0)
            except ValueError:
                pass

        m_red = re.search(r"DriverCarSLBlinkRPM:[ \t]*([0-9.]+)", yaml_str) or re.search(
            r"DriverCarRedLine:[ \t]*([0-9.]+)", yaml_str
        )
        if m_red:
            try:
                val = int(float(m_red.group(1)))
                if val > 2000:
                    self._max_rpm = val
            except ValueError:
                pass

        # Find PlayerCarIdx and corresponding CarScreenName
        player_idx = 0
        m_pidx = re.search(r"DriverCarIdx:\s*(\d+)", yaml_str)
        if m_pidx:
            player_idx = int(m_pidx.group(1))

        # Match the block for CarIdx: <player_idx>
        driver_pattern = re.compile(
            rf"-\s*CarIdx:\s*{player_idx}\b(.*?)(?=\n\s*-\s*CarIdx:|\n[A-Z]|\Z)",
            re.DOTALL,
        )
        m_drv = driver_pattern.search(yaml_str)
        if m_drv:
            m_car = re.search(r"CarScreenName:\s*(.+)", m_drv.group(1))
            if m_car:
                self._car_name = m_car.group(1).strip().strip("'\"")

        # Parse SessionInfo -> Sessions list (SessionNum -> SessionType)
        sess_map: Dict[int, int] = {}
        for m_sess in re.finditer(
            r"-\s*SessionNum:\s*(\d+)(.*?)(?=\n\s*-\s*SessionNum:|\n[A-Z]|\Z)",
            yaml_str,
            re.DOTALL,
        ):
            s_num = int(m_sess.group(1))
            m_stype = re.search(r"SessionType:[ \t]*([^\r\n]+)", m_sess.group(2))
            if m_stype:
                st = m_stype.group(1).strip().strip("'\"").lower()
                if "qualif" in st:
                    sess_map[s_num] = 1  # Classificação
                elif "race" in st:
                    sess_map[s_num] = 2  # Corrida
                elif "time trial" in st or "time attack" in st:
                    sess_map[s_num] = 4  # Time Attack
                else:
                    sess_map[s_num] = 0  # Treino / Practice / Warmup / Offline Testing
        if sess_map:
            self._session_types = sess_map

        # Parse fixed track GPS origin from YAML WeekendInfo so coordinates NEVER shift between sessions/restarts!
        m_tlat = re.search(r"TrackLatitude:[ \t]*([-0-9.]+)", yaml_str)
        m_tlon = re.search(r"TrackLongitude:[ \t]*([-0-9.]+)", yaml_str)
        if m_tlat and m_tlon:
            try:
                tlat = float(m_tlat.group(1))
                tlon = float(m_tlon.group(1))
                if abs(tlat) > 1e-6 or abs(tlon) > 1e-6:
                    self._origin_lat = tlat
                    self._origin_lon = tlon
            except ValueError:
                pass

        if self._track_name != self._last_track:
            self._last_track = self._track_name
            if not (m_tlat and m_tlon):
                self._origin_lat = None
                self._origin_lon = None
            self._last_wx = 0.0
            self._last_wz = 0.0
            self._last_valid_pct = 0.0

    def _get_var(self, buf: bytes, name: str, default: float = 0.0) -> float:
        info = self._var_headers.get(name)
        if not info:
            return default
        vtype, voffset, _ = info
        spec = _TYPE_FMT.get(vtype)
        if not spec or voffset + spec[1] > len(buf):
            return default
        val = struct.unpack_from("<" + spec[0], buf, voffset)[0]
        if isinstance(val, bool):
            return 1.0 if val else 0.0
        if isinstance(val, (int, float)):
            return float(val)
        return default

    def _get_var_360hz(self, buf: bytes, st_name: str, fallback_name: str, default: float = 0.0) -> float:
        """
        Reads iRacing 360Hz high-frequency channels (*_ST arrays with 6 sub-samples per 60Hz tick)
        when available, returning the latest sub-sample for ultra-low-latency fidelity;
        falls back to the standard 60Hz channel if not present.
        """
        info = self._var_headers.get(st_name)
        if info:
            vtype, voffset, vcount = info
            spec = _TYPE_FMT.get(vtype)
            if spec and vcount >= 1 and voffset + spec[1] * vcount <= len(buf):
                vals = struct.unpack_from("<" + spec[0] * vcount, buf, voffset)
                if vals:
                    return float(vals[-1])
        return self._get_var(buf, fallback_name, default)

    def read(self):
        if not self._open():
            return None

        try:
            # Read irsdk_header (112 bytes)
            hdr = self._read_bytes(0, 112)
            (
                ver,
                status,
                _tick_rate,
                session_update,
                session_len,
                session_offset,
                num_vars,
                var_header_offset,
                num_buf,
                buf_len,
            ) = struct.unpack_from("<iiiiiiiiii", hdr, 0)

            # status & 1 == irsdk_stConnected
            if ver < 1 or (status & 1) == 0 or num_buf <= 0 or buf_len <= 0:
                return None

            if not self._var_headers or self._var_header_sig != (num_vars, var_header_offset):
                self._parse_var_headers(num_vars, var_header_offset)
                self._var_header_sig = (num_vars, var_header_offset)

            if session_update != self._session_update:
                self._session_update = session_update
                self._parse_session_info(session_offset, session_len)

            # Pick latest varBuf (starts at byte 48, 4 entries of 16 bytes: tickCount, bufOffset, pad[2])
            best_tick = -1
            best_offset = 0
            for i in range(min(num_buf, 4)):
                tick, boff = struct.unpack_from("<ii", hdr, 48 + i * 16)
                if tick > best_tick and boff > 0:
                    best_tick = tick
                    best_offset = boff

            if best_offset <= 0:
                return None

            buf = self._read_bytes(best_offset, buf_len)

            from acc_reader import ACCSnapshot

            physics = SPageFilePhysics()
            graphics = SPageFileGraphic()
            static = SPageFileStatic()

            # Core driving telemetry
            speed_ms = self._get_var(buf, "Speed", 0.0)
            physics.speedKmh = speed_ms * 3.6
            physics.rpms = int(max(0.0, self._get_var(buf, "RPM", 0.0)))
            ir_gear = int(self._get_var(buf, "Gear", 0.0))
            # ACC convention: 0=R, 1=N, 2=1st, 3=2nd...; iRacing: -1=R, 0=N, 1=1st...
            physics.gear = max(0, ir_gear + 1)
            physics.gas = max(0.0, min(1.0, self._get_var(buf, "Throttle", 0.0)))
            physics.brake = max(0.0, min(1.0, self._get_var(buf, "Brake", 0.0)))
            # SteeringWheelAngle (360Hz _ST when available) in radians -> normalized -1..1
            steer_rad = self._get_var_360hz(buf, "SteeringWheelAngle_ST", "SteeringWheelAngle", 0.0)
            physics.steerAngle = max(-1.0, min(1.0, -steer_rad / 2.5))
            physics.abs = 1.0 if self._get_var(buf, "BrakeABSactive", 0.0) > 0.5 else 0.0
            physics.tc = 0.0

            # G-forces (360Hz _ST when available, m/s^2 -> G)
            lat_g = self._get_var_360hz(buf, "LatAccel_ST", "LatAccel", 0.0) / 9.80665
            long_g = self._get_var_360hz(buf, "LongAccel_ST", "LongAccel", 0.0) / 9.80665
            physics.accG[0] = lat_g
            physics.accG[1] = 0.0
            physics.accG[2] = long_g

            # Temperatures & Fuel (exact values from iRacing only)
            physics.airTemp = self._get_var(buf, "AirTemp", 0.0)
            physics.roadTemp = self._get_var(buf, "TrackTempCrew", 0.0)
            physics.fuel = self._get_var(buf, "FuelLevel", 0.0)

            # Tyres (kPa -> PSI, Celsius, wear 0..1 — exact values from iRacing only)
            kpa_to_psi = 0.1450377
            physics.wheelPressure[0] = self._get_var(buf, "LFcoldPressure", 0.0) * kpa_to_psi
            physics.wheelPressure[1] = self._get_var(buf, "RFcoldPressure", 0.0) * kpa_to_psi
            physics.wheelPressure[2] = self._get_var(buf, "LRcoldPressure", 0.0) * kpa_to_psi
            physics.wheelPressure[3] = self._get_var(buf, "RRcoldPressure", 0.0) * kpa_to_psi

            physics.tyreCoreTemperature[0] = self._get_var(buf, "LFtempCM", 0.0)
            physics.tyreCoreTemperature[1] = self._get_var(buf, "RFtempCM", 0.0)
            physics.tyreCoreTemperature[2] = self._get_var(buf, "LRtempCM", 0.0)
            physics.tyreCoreTemperature[3] = self._get_var(buf, "RRtempCM", 0.0)

            physics.tyreWear[0] = self._get_var(buf, "LFwearM", 1.0)
            physics.tyreWear[1] = self._get_var(buf, "RFwearM", 1.0)
            physics.tyreWear[2] = self._get_var(buf, "LRwearM", 1.0)
            physics.tyreWear[3] = self._get_var(buf, "RRwearM", 1.0)

            # MoTeC HD Engineering channels (iRacing Shared Memory)
            physics.suspensionTravel[0] = self._get_var(buf, "LFshockDefl", 0.0)
            physics.suspensionTravel[1] = self._get_var(buf, "RFshockDefl", 0.0)
            physics.suspensionTravel[2] = self._get_var(buf, "LRshockDefl", 0.0)
            physics.suspensionTravel[3] = self._get_var(buf, "RRshockDefl", 0.0)
            physics.rideHeight[0] = self._get_var(buf, "LFrideHeight", 0.0)
            physics.rideHeight[1] = self._get_var(buf, "LRrideHeight", 0.0)
            physics.pitch = self._get_var(buf, "Pitch", 0.0)
            physics.roll = self._get_var(buf, "Roll", 0.0)

            # Graphics / Session / Lap state
            on_track = self._get_var(buf, "IsOnTrack", 0.0) > 0.5
            in_pit = self._get_var(buf, "OnPitRoad", 0.0) > 0.5
            sess_num = int(self._get_var(buf, "SessionNum", 0.0))
            graphics.session = self._session_types.get(sess_num, 0)
            graphics.status = 2 if on_track else 0
            graphics.isInPit = 1 if in_pit else 0
            graphics.completedLaps = max(0, int(self._get_var(buf, "LapCompleted", 0.0)))
            graphics.iCurrentTime = max(0, int(self._get_var(buf, "LapCurrentLapTime", 0.0) * 1000.0))
            last_lap_s = self._get_var(buf, "LapLastLapTime", 0.0)
            graphics.iLastTime = int(last_lap_s * 1000.0) if last_lap_s > 0 else 0
            raw_pct = self._get_var(buf, "LapDistPct", -1.0)
            if 0.0 <= raw_pct <= 1.0:
                self._last_valid_pct = raw_pct
            graphics.normalizedCarPosition = self._last_valid_pct
            lap_dist = self._get_var(buf, "LapDist", 0.0)
            graphics.distanceTraveled = lap_dist
            # Fallback track length estimation if YAML didn't provide it yet
            if self._track_length <= 10.0 and raw_pct > 0.1 and lap_dist > 50.0:
                self._track_length = lap_dist / raw_pct
            # PlayerTrackSurface: 0=OffTrack, 3=OnTrack; latch invalid for whole lap on off-track or incident
            cur_lap = graphics.completedLaps
            if cur_lap != self._tracked_lap:
                self._tracked_lap = cur_lap
                self._lap_invalidated = False
            surf = int(self._get_var(buf, "PlayerTrackSurface", 3.0))
            inc = int(self._get_var(buf, "PlayerCarMyIncidentCount", 0.0))
            if self._last_incidents >= 0 and inc > self._last_incidents:
                self._lap_invalidated = True
            self._last_incidents = inc
            if surf == 0:
                self._lap_invalidated = True
            graphics.isValidLap = 0 if self._lap_invalidated else 1
            graphics.position = max(0, int(self._get_var(buf, "PlayerCarPosition", 0.0)))

            # World X/Z coordinates from iRacing GPS Lat/Lon projected to local meters,
            # with 60Hz dead-reckoning fallback (Speed + YawNorth) if Lat/Lon ever stalls while moving!
            lat = self._get_var(buf, "Lat", 0.0)
            lon = self._get_var(buf, "Lon", 0.0)
            if not on_track:
                # Reset tick delta while off-track/in-garage so re-entering track never integrates a huge dt
                self._last_tick = -1
            tick_delta = max(0, best_tick - self._last_tick) if self._last_tick >= 0 else 0
            self._last_tick = best_tick
            gps_changed = (abs(lat - self._last_lat) > 1e-11) or (abs(lon - self._last_lon) > 1e-11)
            if (abs(lat) > 1e-6 or abs(lon) > 1e-6) and (gps_changed or speed_ms < 2.0 or self._origin_lat is None):
                if self._origin_lat is None or self._origin_lon is None:
                    self._origin_lat = lat
                    self._origin_lon = lon
                meters_per_deg_lat = 111320.0
                meters_per_deg_lon = 111320.0 * math.cos(math.radians(self._origin_lat))
                wx = (lon - self._origin_lon) * meters_per_deg_lon
                wz = -(lat - self._origin_lat) * meters_per_deg_lat
                self._last_wx = wx
                self._last_wz = wz
                self._last_lat = lat
                self._last_lon = lon
            elif speed_ms >= 2.0 and tick_delta > 0:
                # High-precision 2D velocity-vector dead-reckoning (VelocityX forward + VelocityY lateral
                # rotated by YawNorth) so slip angle / drifting never introduces heading error!
                dt = min(0.1, tick_delta / 60.0)
                yaw_n = self._get_var(buf, "YawNorth", 0.0)
                vx_body = self._get_var(buf, "VelocityX", speed_ms)
                vy_body = self._get_var(buf, "VelocityY", 0.0)
                sin_y = math.sin(yaw_n)
                cos_y = math.cos(yaw_n)
                # Forward = (sin_y, -cos_y) in (East/+X, South/+Z); Left = (-cos_y, -sin_y)
                world_vx = vx_body * sin_y - vy_body * cos_y
                world_vz = -vx_body * cos_y - vy_body * sin_y
                wx = self._last_wx + world_vx * dt
                wz = self._last_wz + world_vz * dt
                self._last_wx = wx
                self._last_wz = wz
            else:
                wx = self._last_wx
                wz = self._last_wz

            graphics.carCoordinates[0][0] = wx
            graphics.carCoordinates[0][1] = self._get_var(buf, "Alt", 0.0)
            graphics.carCoordinates[0][2] = wz

            # Real GPS (WGS84) of the car, rebuilt from the fixed track origin + world X/Z so it is gap-free
            # (includes the 60Hz dead-reckoning fallback). Recorded on every telemetry point as lat/lon/alt.
            try:
                if self._origin_lat is not None and self._origin_lon is not None:
                    cos_o = max(1e-6, math.cos(math.radians(self._origin_lat)))
                    graphics.gpsLat = float(self._origin_lat - wz / 111320.0)
                    graphics.gpsLon = float(self._origin_lon + wx / (111320.0 * cos_o))
                    graphics.gpsAlt = float(self._get_var(buf, "Alt", 0.0))
                else:
                    graphics.gpsLat = 0.0
                    graphics.gpsLon = 0.0
                    graphics.gpsAlt = 0.0
            except Exception:
                graphics.gpsLat = 0.0
                graphics.gpsLon = 0.0
                graphics.gpsAlt = 0.0

            # Static track & car info (supports ALL iRacing tracks and cars dynamically)
            static.smVersion = "iRacing"
            static.track = self._track_name[:32]
            static.carModel = self._car_name[:32]
            static.trackSPlineLength = self._track_length
            static.maxRpm = self._max_rpm

            return ACCSnapshot(
                physics=physics,
                graphics=graphics,
                static=static,
                native_incident_count=inc,
            )
        except Exception:
            self.close()
            return None
