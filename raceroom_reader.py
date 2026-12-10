"""
Windows Shared Memory reader for RaceRoom Racing Experience (RRRE).
Reads $R3E via Win32 OpenFileMappingW(FILE_MAP_READ) using the EXACT struct layout of the
official KW Studios r3e.h (v3.6, pack=1) and maps live telemetry into ACCSnapshot so
lap_recorder.py works seamlessly for ALL RaceRoom tracks and cars.
"""

import ctypes
from ctypes import wintypes
import math
from typing import Optional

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

R3E_SHARED_MEMORY_NAMES = ("Local\\$R3E", "$R3E", "Global\\$R3E")
RPS_TO_RPM = 60.0 / (2.0 * math.pi)
KPA_TO_PSI = 0.1450377


class _V32(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float), ("z", ctypes.c_float)]


class _V64(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double), ("z", ctypes.c_double)]


class _TireTemp(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("current_temp", ctypes.c_float * 3),
        ("optimal_temp", ctypes.c_float),
        ("cold_temp", ctypes.c_float),
        ("hot_temp", ctypes.c_float),
    ]


class _BrakeTemp(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("current_temp", ctypes.c_float),
        ("optimal_temp", ctypes.c_float),
        ("cold_temp", ctypes.c_float),
        ("hot_temp", ctypes.c_float),
    ]


class _PlayerData(ctypes.Structure):
    _pack_ = 1
    _fields_ = (
        [("user_id", ctypes.c_int32), ("game_simulation_ticks", ctypes.c_int32), ("game_simulation_time", ctypes.c_double)]
        + [
            (n, _V64)
            for n in (
                "position", "velocity", "local_velocity", "acceleration", "local_acceleration",
                "orientation", "rotation", "angular_acceleration", "angular_velocity",
                "local_angular_velocity", "local_g_force",
            )
        ]
        + [
            (n, ctypes.c_double)
            for n in (
                "steering_force", "steering_force_percentage", "engine_torque", "current_downforce",
                "voltage", "ers_level", "power_mgu_h", "power_mgu_k", "torque_mgu_k",
            )
        ]
        + [
            (n, ctypes.c_double * 4)
            for n in ("suspension_deflection", "suspension_velocity", "camber", "ride_height")
        ]
        + [
            (n, ctypes.c_double)
            for n in (
                "front_wing_height", "front_roll_angle", "rear_roll_angle",
                "third_spring_suspension_deflection_front", "third_spring_suspension_velocity_front",
                "third_spring_suspension_deflection_rear", "third_spring_suspension_velocity_rear",
                "unused1", "unused2", "unused3",
            )
        ]
    )


class _Flags(ctypes.Structure):
    _pack_ = 1
    _fields_ = (
        [
            ("yellow", ctypes.c_int32),
            ("yellowCausedIt", ctypes.c_int32),
            ("yellowOvertake", ctypes.c_int32),
            ("yellowPositionsGained", ctypes.c_int32),
            ("sector_yellow", ctypes.c_int32 * 3),
            ("closest_yellow_distance_into_track", ctypes.c_float),
        ]
        + [(n, ctypes.c_int32) for n in ("blue", "black", "green", "checkered", "white", "black_and_white")]
    )


class _Penalties(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        (n, ctypes.c_float)
        for n in ("drive_through", "stop_and_go", "pit_stop", "time_deduction", "slow_down")
    ]


class _DriverInfo(ctypes.Structure):
    _pack_ = 1
    _fields_ = (
        [("name", ctypes.c_char * 64)]
        + [
            (n, ctypes.c_int32)
            for n in (
                "car_number", "class_id", "model_id", "team_id", "livery_id", "manufacturer_id",
                "user_id", "slot_id", "class_performance_index", "engine_type",
            )
        ]
        + [(n, ctypes.c_float) for n in ("car_width", "car_length", "rating", "reputation", "unused1", "unused2")]
    )


def _i(*names):
    return [(n, ctypes.c_int32) for n in names]


def _f(*names):
    return [(n, ctypes.c_float) for n in names]


class R3ESharedHeader(ctypes.Structure):
    """Exact prefix of the official r3e.h `r3e_shared` struct (v3.6, pack=1)."""

    _pack_ = 1
    _fields_ = (
        _i(
            "version_major", "version_minor", "all_drivers_offset", "driver_data_size",
            "game_mode", "game_paused", "game_in_menus", "game_in_replay", "game_using_vr",
            "game_player_in_garage",
        )
        + [("player", _PlayerData), ("track_name", ctypes.c_char * 64), ("layout_name", ctypes.c_char * 64)]
        + _i("track_id", "layout_id")
        + _f("layout_length", "sector_start_1", "sector_start_2", "sector_start_3")
        + [("race_session_laps", ctypes.c_int32 * 3), ("race_session_minutes", ctypes.c_int32 * 3)]
        + _i("event_index", "session_type", "session_iteration", "session_length_format")
        + _f("session_pit_speed_limit")
        + _i("session_phase", "start_lights", "tire_wear_active", "fuel_use_active", "number_of_laps")
        + _f("session_time_duration", "session_time_remaining")
        + _i(
            "max_incident_points", "start_mode", "start_group_count",
            "pit_window_status", "pit_window_start", "pit_window_end", "in_pitlane", "pit_menu_selection",
        )
        + [("pit_menu_state", ctypes.c_int32 * 12)]
        + _i("pit_state")
        + _f("pit_total_duration", "pit_elapsed_time")
        + _i("pit_action", "num_pitstops")
        + _f("pit_min_duration_total", "pit_min_duration_left")
        + [("flags", _Flags)]
        + _i("position", "position_class", "finish_status", "cut_track_warnings")
        + [("penalties", _Penalties)]
        + _i("num_penalties", "completed_laps", "current_lap_valid", "track_sector")
        + _f("lap_distance", "lap_distance_fraction", "lap_time_best_leader", "lap_time_best_leader_class")
        + [("session_best_lap_sector_times", ctypes.c_float * 3)]
        + _f("lap_time_best_self")
        + [("sector_time_best_self", ctypes.c_float * 3)]
        + _f("lap_time_previous_self")
        + [("sector_time_previous_self", ctypes.c_float * 3)]
        + _f("lap_time_current_self")
        + [("sector_time_current_self", ctypes.c_float * 3)]
        + _f(
            "lap_time_delta_leader", "lap_time_delta_leader_class", "time_delta_front",
            "time_delta_behind", "time_delta_best_self",
        )
        + [
            ("best_individual_sector_time_self", ctypes.c_float * 3),
            ("best_individual_sector_time_leader", ctypes.c_float * 3),
            ("best_individual_sector_time_leader_class", ctypes.c_float * 3),
        ]
        + _i("incident_points", "lap_valid_state", "prev_lap_valid")
        + _f("discharge_rate", "brake_regen", "unused1")
        + [("vehicle_info", _DriverInfo), ("player_name", ctypes.c_char * 64)]
        + _i("control_type")
        + _f("car_speed", "engine_rps", "max_engine_rps", "upshift_rps")
        + _i("gear", "num_gears")
        + [("car_cg_location", _V32), ("car_orientation", _V32), ("local_acceleration", _V32)]
        + _f(
            "total_mass", "fuel_left", "fuel_capacity", "fuel_per_lap",
            "virtual_energy_left", "virtual_energy_capacity", "virtual_energy_per_lap",
            "engine_temp", "engine_oil_temp", "fuel_pressure", "engine_oil_pressure", "turbo_pressure",
            "throttle", "throttle_raw", "brake", "brake_raw", "clutch", "clutch_raw", "steer_input_raw",
        )
        + _i("steer_lock_degrees", "steer_wheel_range_degrees")
        + [("aid_settings", ctypes.c_int32 * 5), ("drs", ctypes.c_int32 * 4)]
        + _i("pit_limiter")
        + [("push_to_pass", ctypes.c_byte * 20)]
        + _f("brake_bias")
        + _i("drs_numActivationsTotal", "ptp_numActivationsTotal")
        + _f("battery_soc", "water_left")
        + _i("abs_setting", "headlights", "steer_wheel_max_rotation", "tire_type")
        + [
            ("tire_rps", ctypes.c_float * 4),
            ("tire_speed", ctypes.c_float * 4),
            ("tire_grip", ctypes.c_float * 4),
            ("tire_wear", ctypes.c_float * 4),
            ("tire_flatspot", ctypes.c_int32 * 4),
            ("tire_pressure", ctypes.c_float * 4),
            ("tire_dirt", ctypes.c_float * 4),
            ("tire_temp", _TireTemp * 4),
        ]
        + _i("tire_type_front", "tire_type_rear", "tire_subtype_front", "tire_subtype_rear")
        + [("brake_temp", _BrakeTemp * 4), ("brake_pressure", ctypes.c_float * 4)]
    )


def _decode_str(raw: bytes) -> str:
    try:
        return raw.split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
    except Exception:
        return ""


def _ms(seconds: float) -> int:
    return int(round(seconds * 1000.0)) if seconds and seconds > 0 else 0


class RaceRoomSharedMemoryReader:
    """Reads RaceRoom Racing Experience ($R3E) Shared Memory into ACCSnapshot."""

    def __init__(self) -> None:
        self._handle: Optional[int] = None
        self._view: Optional[int] = None
        self._packet_id = 0

    def _open(self) -> bool:
        if self._view:
            return True
        size = ctypes.sizeof(R3ESharedHeader)
        for name in R3E_SHARED_MEMORY_NAMES:
            handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, name)
            if handle:
                view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, size)
                if view:
                    self._handle = handle
                    self._view = view
                    return True
                kernel32.CloseHandle(handle)
        return False

    def close(self) -> None:
        if self._view:
            kernel32.UnmapViewOfFile(self._view)
            self._view = None
        if self._handle:
            kernel32.CloseHandle(self._handle)
            self._handle = None

    def read(self):
        if not self._open() or not self._view:
            return None

        try:
            raw = R3ESharedHeader.from_address(self._view)
            if raw.version_major != 3:
                return None
            # Shared memory exists but nothing is driving yet (game booting / main menu)
            track_base = _decode_str(raw.track_name)
            if not track_base and raw.game_in_menus:
                return None

            from acc_reader import ACCSnapshot

            self._packet_id += 1
            physics = SPageFilePhysics()
            graphics = SPageFileGraphic()
            static = SPageFileStatic()

            layout = _decode_str(raw.layout_name)
            track_full = track_base or "RaceRoom Track"
            if layout and layout.lower() not in track_full.lower():
                track_full = f"{track_full} - {layout}"
            car_name = _decode_str(raw.vehicle_info.name) or "RaceRoom Car"

            static.smVersion = "RaceRoom"
            static.track = track_full[:32]
            static.carModel = car_name[:32]
            static.trackSPlineLength = max(0.0, float(raw.layout_length))
            static.maxRpm = int(max(6000.0, float(raw.max_engine_rps) * RPS_TO_RPM))
            static.maxFuel = max(0.0, float(raw.fuel_capacity))

            # Status: 0=OFF, 1=REPLAY, 2=LIVE, 3=PAUSE
            if raw.game_in_menus or raw.game_player_in_garage == 1:
                graphics.status = 0
            elif raw.game_in_replay:
                graphics.status = 1
            elif raw.game_paused:
                graphics.status = 3
            else:
                graphics.status = 2

            # R3E session: 0=Practice, 1=Qualify, 2=Race, 3=Warmup -> ACC: 0/1/2
            graphics.session = 1 if raw.session_type == 1 else (2 if raw.session_type == 2 else 0)

            completed = max(0, int(raw.completed_laps))
            graphics.completedLaps = completed
            graphics.iCurrentTime = _ms(float(raw.lap_time_current_self))
            graphics.iLastTime = _ms(float(raw.lap_time_previous_self))
            graphics.iBestTime = _ms(float(raw.lap_time_best_self))
            graphics.normalizedCarPosition = max(0.0, min(1.0, float(raw.lap_distance_fraction)))

            invalid_state = int(raw.lap_valid_state) in (1, 2)
            graphics.isValidLap = 0 if (raw.current_lap_valid == 0 or invalid_state) else 1
            pit = 1 if raw.in_pitlane > 0 else 0
            graphics.isInPit = pit
            graphics.isInPitLane = pit
            graphics.fuelXLap = max(0.0, float(raw.fuel_per_lap))

            sector = max(1, min(3, int(raw.track_sector) if raw.track_sector > 0 else 1))
            graphics.currentSectorIndex = sector - 1
            if sector == 1:
                graphics.lastSectorTime = _ms(float(raw.sector_time_previous_self[2]))
            else:
                graphics.lastSectorTime = _ms(float(raw.sector_time_current_self[sector - 2]))

            # World position (X, Y, Z) of the player car
            graphics.carCoordinates[0][0] = float(raw.player.position.x)
            graphics.carCoordinates[0][1] = float(raw.player.position.y)
            graphics.carCoordinates[0][2] = float(raw.player.position.z)

            # Physics
            physics.packetId = self._packet_id
            physics.speedKmh = max(0.0, float(raw.car_speed) * 3.6)
            physics.rpms = max(0, int(round(float(raw.engine_rps) * RPS_TO_RPM)))
            # R3E gear: -1=R, 0=N, 1=1st -> ACC: 0=R, 1=N, 2=1st
            physics.gear = 1 if raw.gear < -1 else int(raw.gear) + 1
            physics.gas = max(0.0, min(1.0, float(raw.throttle)))
            physics.brake = max(0.0, min(1.0, float(raw.brake)))
            physics.clutch = max(0.0, min(1.0, float(raw.clutch)))
            physics.steerAngle = max(-1.0, min(1.0, float(raw.steer_input_raw)))
            physics.fuel = max(0.0, float(raw.fuel_left))
            physics.airTemp = 24.0
            physics.roadTemp = 30.0
            # Driver g-force (local to car, in g): x = lateral, z = longitudinal
            physics.accG[0] = float(raw.player.local_g_force.x)
            physics.accG[1] = float(raw.player.local_g_force.y)
            physics.accG[2] = float(raw.player.local_g_force.z)
            for i in range(4):
                center = float(raw.tire_temp[i].current_temp[1])
                physics.tyreCoreTemperature[i] = max(0.0, center)
                kpa = float(raw.tire_pressure[i])
                physics.wheelPressure[i] = max(0.0, kpa * KPA_TO_PSI)
                wear = float(raw.tire_wear[i])
                physics.tyreWear[i] = max(0.0, min(1.0, wear)) if wear >= 0 else 1.0
                physics.brakeTemp[i] = max(0.0, float(raw.brake_temp[i].current_temp))

            return ACCSnapshot(physics=physics, graphics=graphics, static=static)
        except Exception:
            self.close()
            return None
