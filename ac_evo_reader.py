"""
Assetto Corsa EVO (ACE) Shared Memory Reader.

Reads the native Kunos AC EVO shared memory segments:
  - Local\\acevo_pmf_physics  (SPageFilePhysics — identical layout to ACC)
  - Local\\acevo_pmf_graphics (SPageFileGraphicEvo — #pragma pack(4))
  - Local\\acevo_pmf_static   (SPageFileStaticEvo — #pragma pack(4))

Maps all fields into the standard ACCSnapshot (SPageFilePhysics, SPageFileGraphic,
SPageFileStatic) so the BESTLAPS collector pipeline, lap recorder, and web studio
work seamlessly at up to 333 Hz.
"""
from __future__ import annotations

import ctypes
import mmap
from dataclasses import dataclass
from typing import Optional

from acc_structs import (
    SPageFileGraphic,
    SPageFilePhysics,
    SPageFileStatic,
)


@dataclass
class _ACEVOSnapshot:
    physics: SPageFilePhysics
    graphics: SPageFileGraphic
    static: SPageFileStatic

# ─── AC EVO Shared Memory Sub-Structs (#pragma pack(4)) ──────────────────────


class SMEvoTyreState(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("slip", ctypes.c_float),
        ("lock", ctypes.c_bool),
        ("tyre_pression", ctypes.c_float),
        ("tyre_temperature_c", ctypes.c_float),
        ("brake_temperature_c", ctypes.c_float),
        ("brake_pressure", ctypes.c_float),
        ("tyre_temperature_left", ctypes.c_float),
        ("tyre_temperature_center", ctypes.c_float),
        ("tyre_temperature_right", ctypes.c_float),
        ("tyre_compound_front", ctypes.c_char * 33),
        ("tyre_compound_rear", ctypes.c_char * 33),
        ("tyre_normalized_pressure", ctypes.c_float),
        ("tyre_normalized_temperature_left", ctypes.c_float),
        ("tyre_normalized_temperature_center", ctypes.c_float),
        ("tyre_normalized_temperature_right", ctypes.c_float),
        ("brake_normalized_temperature", ctypes.c_float),
        ("tyre_normalized_temperature_core", ctypes.c_float),
        ("place_holder", ctypes.c_char * 128),
    ]


class SMEvoDamageState(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("damage_front", ctypes.c_float),
        ("damage_rear", ctypes.c_float),
        ("damage_left", ctypes.c_float),
        ("damage_right", ctypes.c_float),
        ("damage_center", ctypes.c_float),
        ("damage_suspension_lf", ctypes.c_float),
        ("damage_suspension_rf", ctypes.c_float),
        ("damage_suspension_lr", ctypes.c_float),
        ("damage_suspension_rr", ctypes.c_float),
        ("place_holder", ctypes.c_char * 92),
    ]


class SMEvoPitInfo(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("damage", ctypes.c_int8),
        ("fuel", ctypes.c_int8),
        ("tyres_lf", ctypes.c_int8),
        ("tyres_rf", ctypes.c_int8),
        ("tyres_lr", ctypes.c_int8),
        ("tyres_rr", ctypes.c_int8),
        ("place_holder", ctypes.c_char * 58),
    ]


class SMEvoElectronics(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("tc_level", ctypes.c_int8),
        ("tc_cut_level", ctypes.c_int8),
        ("abs_level", ctypes.c_int8),
        ("esc_level", ctypes.c_int8),
        ("ebb_level", ctypes.c_int8),
        ("brake_bias", ctypes.c_float),
        ("engine_map_level", ctypes.c_int8),
        ("turbo_level", ctypes.c_float),
        ("ers_deployment_map", ctypes.c_int8),
        ("ers_recharge_map", ctypes.c_float),
        ("is_ers_heat_charging_on", ctypes.c_bool),
        ("is_ers_overtake_mode_on", ctypes.c_bool),
        ("is_drs_open", ctypes.c_bool),
        ("diff_power_level", ctypes.c_int8),
        ("diff_coast_level", ctypes.c_int8),
        ("front_bump_damper_level", ctypes.c_int8),
        ("front_rebound_damper_level", ctypes.c_int8),
        ("rear_bump_damper_level", ctypes.c_int8),
        ("rear_rebound_damper_level", ctypes.c_int8),
        ("is_ignition_on", ctypes.c_bool),
        ("is_pitlimiter_on", ctypes.c_bool),
        ("active_performance_mode", ctypes.c_int8),
        ("place_holder", ctypes.c_char * 88),
    ]


class SMEvoInstrumentation(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("main_light_stage", ctypes.c_int8),
        ("special_light_stage", ctypes.c_int8),
        ("cockpit_light_stage", ctypes.c_int8),
        ("wiper_level", ctypes.c_int8),
        ("rain_lights", ctypes.c_bool),
        ("direction_light_left", ctypes.c_bool),
        ("direction_light_right", ctypes.c_bool),
        ("flashing_lights", ctypes.c_bool),
        ("warning_lights", ctypes.c_bool),
        ("selected_display_index", ctypes.c_int8),
        ("display_current_page_index", ctypes.c_int8 * 16),
        ("are_headlights_visible", ctypes.c_bool),
        ("place_holder", ctypes.c_char * 101),
    ]


class SMEvoSessionState(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("phase_name", ctypes.c_char * 33),
        ("time_left", ctypes.c_char * 15),
        ("time_left_ms", ctypes.c_int32),
        ("wait_time", ctypes.c_char * 15),
        ("total_lap", ctypes.c_int32),
        ("current_lap", ctypes.c_int32),
        ("lights_on", ctypes.c_int32),
        ("lights_mode", ctypes.c_int32),
        ("lap_length_km", ctypes.c_float),
        ("end_session_flag", ctypes.c_int32),
        ("time_to_next_session", ctypes.c_char * 15),
        ("disconnected_from_server", ctypes.c_bool),
        ("restart_season_enabled", ctypes.c_bool),
        ("ui_enable_drive", ctypes.c_bool),
        ("ui_enable_setup", ctypes.c_bool),
        ("is_ready_to_next_blinking", ctypes.c_bool),
        ("show_waiting_for_players", ctypes.c_bool),
        ("place_holder", ctypes.c_char * 140),
    ]


class SMEvoTimingState(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("current_laptime", ctypes.c_char * 15),
        ("delta_current", ctypes.c_char * 15),
        ("delta_current_p", ctypes.c_int32),
        ("last_laptime", ctypes.c_char * 15),
        ("delta_last", ctypes.c_char * 15),
        ("delta_last_p", ctypes.c_int32),
        ("best_laptime", ctypes.c_char * 15),
        ("ideal_laptime", ctypes.c_char * 15),
        ("total_time", ctypes.c_char * 15),
        ("is_invalid", ctypes.c_bool),
        ("place_holder", ctypes.c_char * 137),
    ]


class SMEvoAssistsState(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("auto_gear", ctypes.c_uint8),
        ("auto_blip", ctypes.c_uint8),
        ("auto_clutch", ctypes.c_uint8),
        ("auto_clutch_on_start", ctypes.c_uint8),
        ("manual_ignition_e_start", ctypes.c_uint8),
        ("auto_pit_limiter", ctypes.c_uint8),
        ("standing_start_assist", ctypes.c_uint8),
        ("auto_steer", ctypes.c_float),
        ("arcade_stability_control", ctypes.c_float),
        ("place_holder", ctypes.c_char * 48),
    ]


class SPageFileGraphicEvo(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("packetId", ctypes.c_int32),
        ("status", ctypes.c_int32),
        ("focused_car_id_a", ctypes.c_uint64),
        ("focused_car_id_b", ctypes.c_uint64),
        ("player_car_id_a", ctypes.c_uint64),
        ("player_car_id_b", ctypes.c_uint64),
        ("rpm", ctypes.c_uint16),
        ("is_rpm_limiter_on", ctypes.c_bool),
        ("is_change_up_rpm", ctypes.c_bool),
        ("is_change_down_rpm", ctypes.c_bool),
        ("tc_active", ctypes.c_bool),
        ("abs_active", ctypes.c_bool),
        ("esc_active", ctypes.c_bool),
        ("launch_active", ctypes.c_bool),
        ("is_ignition_on", ctypes.c_bool),
        ("is_engine_running", ctypes.c_bool),
        ("kers_is_charging", ctypes.c_bool),
        ("is_wrong_way", ctypes.c_bool),
        ("is_drs_available", ctypes.c_bool),
        ("battery_is_charging", ctypes.c_bool),
        ("is_max_kj_per_lap_reached", ctypes.c_bool),
        ("is_max_charge_kj_per_lap_reached", ctypes.c_bool),
        ("display_speed_kmh", ctypes.c_int16),
        ("display_speed_mph", ctypes.c_int16),
        ("display_speed_ms", ctypes.c_int16),
        ("pitspeeding_delta", ctypes.c_float),
        ("gear_int", ctypes.c_int16),
        ("rpm_percent", ctypes.c_float),
        ("gas_percent", ctypes.c_float),
        ("brake_percent", ctypes.c_float),
        ("handbrake_percent", ctypes.c_float),
        ("clutch_percent", ctypes.c_float),
        ("steering_percent", ctypes.c_float),
        ("ffb_strength", ctypes.c_float),
        ("car_ffb_mupliplier", ctypes.c_float),
        ("water_temperature_percent", ctypes.c_float),
        ("water_pressure_bar", ctypes.c_float),
        ("fuel_pressure_bar", ctypes.c_float),
        ("water_temperature_c", ctypes.c_int8),
        ("air_temperature_c", ctypes.c_int8),
        ("oil_temperature_c", ctypes.c_float),
        ("oil_pressure_bar", ctypes.c_float),
        ("exhaust_temperature_c", ctypes.c_float),
        ("g_forces_x", ctypes.c_float),
        ("g_forces_y", ctypes.c_float),
        ("g_forces_z", ctypes.c_float),
        ("turbo_boost", ctypes.c_float),
        ("turbo_boost_level", ctypes.c_float),
        ("turbo_boost_perc", ctypes.c_float),
        ("steer_degrees", ctypes.c_int32),
        ("current_km", ctypes.c_float),
        ("total_km", ctypes.c_uint32),
        ("total_driving_time_s", ctypes.c_uint32),
        ("time_of_day_hours", ctypes.c_int32),
        ("time_of_day_minutes", ctypes.c_int32),
        ("time_of_day_seconds", ctypes.c_int32),
        ("delta_time_ms", ctypes.c_int32),
        ("current_lap_time_ms", ctypes.c_int32),
        ("predicted_lap_time_ms", ctypes.c_int32),
        ("fuel_liter_current_quantity", ctypes.c_float),
        ("fuel_liter_current_quantity_percent", ctypes.c_float),
        ("fuel_liter_per_km", ctypes.c_float),
        ("km_per_fuel_liter", ctypes.c_float),
        ("current_torque", ctypes.c_float),
        ("current_bhp", ctypes.c_int32),
        ("tyre_lf", SMEvoTyreState),
        ("tyre_rf", SMEvoTyreState),
        ("tyre_lr", SMEvoTyreState),
        ("tyre_rr", SMEvoTyreState),
        ("npos", ctypes.c_float),
        ("kers_charge_perc", ctypes.c_float),
        ("kers_current_perc", ctypes.c_float),
        ("control_lock_time", ctypes.c_float),
        ("car_damage", SMEvoDamageState),
        ("car_location", ctypes.c_int32),
        ("pit_info", SMEvoPitInfo),
        ("fuel_liter_used", ctypes.c_float),
        ("fuel_liter_per_lap", ctypes.c_float),
        ("laps_possible_with_fuel", ctypes.c_float),
        ("battery_temperature", ctypes.c_float),
        ("battery_voltage", ctypes.c_float),
        ("instantaneous_fuel_liter_per_km", ctypes.c_float),
        ("instantaneous_km_per_fuel_liter", ctypes.c_float),
        ("gear_rpm_window", ctypes.c_float),
        ("instrumentation", SMEvoInstrumentation),
        ("instrumentation_min_limit", SMEvoInstrumentation),
        ("instrumentation_max_limit", SMEvoInstrumentation),
        ("electronics", SMEvoElectronics),
        ("electronics_min_limit", SMEvoElectronics),
        ("electronics_max_limit", SMEvoElectronics),
        ("electronics_is_modifiable", SMEvoElectronics),
        ("total_lap_count", ctypes.c_int32),
        ("current_pos", ctypes.c_uint32),
        ("total_drivers", ctypes.c_uint32),
        ("last_laptime_ms", ctypes.c_int32),
        ("best_laptime_ms", ctypes.c_int32),
        ("flag", ctypes.c_int32),
        ("global_flag", ctypes.c_int32),
        ("max_gears", ctypes.c_uint32),
        ("engine_type", ctypes.c_int32),
        ("has_kers", ctypes.c_bool),
        ("is_last_lap", ctypes.c_bool),
        ("performance_mode_name", ctypes.c_char * 33),
        ("diff_coast_raw_value", ctypes.c_float),
        ("diff_power_raw_value", ctypes.c_float),
        ("race_cut_gained_time_ms", ctypes.c_int32),
        ("distance_to_deadline", ctypes.c_int32),
        ("race_cut_current_delta", ctypes.c_float),
        ("session_state", SMEvoSessionState),
        ("timing_state", SMEvoTimingState),
        ("player_ping", ctypes.c_int32),
        ("player_latency", ctypes.c_int32),
        ("player_cpu_usage", ctypes.c_int32),
        ("player_cpu_usage_avg", ctypes.c_int32),
        ("player_qos", ctypes.c_int32),
        ("player_qos_avg", ctypes.c_int32),
        ("player_fps", ctypes.c_int32),
        ("player_fps_avg", ctypes.c_int32),
        ("driver_name", ctypes.c_char * 33),
        ("driver_surname", ctypes.c_char * 33),
        ("car_model", ctypes.c_char * 33),
        ("is_in_pit_box", ctypes.c_bool),
        ("is_in_pit_lane", ctypes.c_bool),
        ("is_valid_lap", ctypes.c_bool),
        ("car_coordinates", (ctypes.c_float * 3) * 60),
        ("gap_ahead", ctypes.c_float),
        ("gap_behind", ctypes.c_float),
        ("active_cars", ctypes.c_uint8),
        ("fuel_per_lap", ctypes.c_float),
        ("fuel_estimated_laps", ctypes.c_float),
        ("assists_state", SMEvoAssistsState),
        ("max_fuel", ctypes.c_float),
        ("max_turbo_boost", ctypes.c_float),
        ("use_single_compound", ctypes.c_bool),
        ("car_ids", (ctypes.c_uint64 * 2) * 60),
    ]


class SPageFileStaticEvo(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("sm_version", ctypes.c_char * 15),
        ("ac_evo_version", ctypes.c_char * 15),
        ("session", ctypes.c_int32),
        ("session_name", ctypes.c_char * 33),
        ("event_id", ctypes.c_uint8),
        ("session_id", ctypes.c_uint8),
        ("starting_grip", ctypes.c_int32),
        ("starting_ambient_temperature_c", ctypes.c_float),
        ("starting_ground_temperature_c", ctypes.c_float),
        ("is_static_weather", ctypes.c_bool),
        ("is_timed_race", ctypes.c_bool),
        ("is_online", ctypes.c_bool),
        ("number_of_sessions", ctypes.c_int32),
        ("nation", ctypes.c_char * 33),
        ("longitude", ctypes.c_float),
        ("latitude", ctypes.c_float),
        ("track", ctypes.c_char * 33),
        ("track_configuration", ctypes.c_char * 33),
        ("track_length_m", ctypes.c_float),
    ]


def _decode_cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()


def _exists_shm(name: str) -> bool:
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenFileMappingW(4, False, name)  # FILE_MAP_READ = 4
        if h:
            k32.CloseHandle(h)
            return True
    except Exception:
        pass
    return False


# ─── Reader ──────────────────────────────────────────────────────────────────


class ACEVOSharedMemoryReader:
    """Reads Assetto Corsa EVO Shared Memory and maps it to ACCSnapshot."""

    SHM_PHYSICS = "Local\\acevo_pmf_physics"
    SHM_GRAPHICS = "Local\\acevo_pmf_graphics"
    SHM_STATIC = "Local\\acevo_pmf_static"

    def __init__(self) -> None:
        self._phys_mm: Optional[mmap.mmap] = None
        self._gfx_mm: Optional[mmap.mmap] = None
        self._stat_mm: Optional[mmap.mmap] = None
        self._connected: bool = False
        self._last_max_rpm: int = 8000

    def connect(self) -> bool:
        """Attempt to open AC EVO shared memory segments (only if already created by the game)."""
        if self._connected:
            return True
        if not (_exists_shm(self.SHM_PHYSICS) and _exists_shm(self.SHM_GRAPHICS)):
            return False
        try:
            self._phys_mm = mmap.mmap(
                -1, ctypes.sizeof(SPageFilePhysics),
                tagname=self.SHM_PHYSICS, access=mmap.ACCESS_READ,
            )
            self._gfx_mm = mmap.mmap(
                -1, ctypes.sizeof(SPageFileGraphicEvo),
                tagname=self.SHM_GRAPHICS, access=mmap.ACCESS_READ,
            )
            if _exists_shm(self.SHM_STATIC):
                self._stat_mm = mmap.mmap(
                    -1, ctypes.sizeof(SPageFileStaticEvo),
                    tagname=self.SHM_STATIC, access=mmap.ACCESS_READ,
                )
            self._connected = True
            return True
        except Exception:
            self.disconnect()
            return False

    def disconnect(self) -> None:
        for attr in ("_phys_mm", "_gfx_mm", "_stat_mm"):
            mm = getattr(self, attr, None)
            if mm is not None:
                try:
                    mm.close()
                except Exception:
                    pass
                setattr(self, attr, None)
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def read(self) -> Optional[_ACEVOSnapshot]:
        if not self._connected and not self.connect():
            return None
        # Check if AC EVO closed its shared memory
        if not _exists_shm(self.SHM_PHYSICS):
            self.disconnect()
            return None
        try:
            self._phys_mm.seek(0)
            phys = SPageFilePhysics.from_buffer_copy(
                self._phys_mm.read(ctypes.sizeof(SPageFilePhysics))
            )

            self._gfx_mm.seek(0)
            evo_g = SPageFileGraphicEvo.from_buffer_copy(
                self._gfx_mm.read(ctypes.sizeof(SPageFileGraphicEvo))
            )

            evo_s: Optional[SPageFileStaticEvo] = None
            if self._stat_mm is not None:
                self._stat_mm.seek(0)
                evo_s = SPageFileStaticEvo.from_buffer_copy(
                    self._stat_mm.read(ctypes.sizeof(SPageFileStaticEvo))
                )
            elif _exists_shm(self.SHM_STATIC):
                try:
                    self._stat_mm = mmap.mmap(
                        -1, ctypes.sizeof(SPageFileStaticEvo),
                        tagname=self.SHM_STATIC, access=mmap.ACCESS_READ,
                    )
                    self._stat_mm.seek(0)
                    evo_s = SPageFileStaticEvo.from_buffer_copy(
                        self._stat_mm.read(ctypes.sizeof(SPageFileStaticEvo))
                    )
                except Exception:
                    evo_s = None

            # Map SPageFileGraphicEvo -> SPageFileGraphic
            gfx = SPageFileGraphic()
            gfx.packetId = evo_g.packetId
            gfx.status = evo_g.status
            # Map AC EVO session_name (primary) and session enum (fallback) to AC_SESSION_TYPE:
            # 0=Treino, 1=Classificação, 2=Corrida, 3=Hotlap, 4=Time Attack, 5=Drift, 6=Drag, 7=Hotstint, 8=Superpole
            if evo_s is not None:
                sname = _decode_cstr(evo_s.session_name).lower()
                if "race" in sname or "corrida" in sname:
                    gfx.session = 2
                elif "qualif" in sname or "classif" in sname:
                    gfx.session = 1
                elif "superpole" in sname:
                    gfx.session = 8
                elif "hotstint" in sname or "hot-stint" in sname or "hot stint" in sname:
                    gfx.session = 7
                elif "hotlap" in sname or "hot lap" in sname:
                    gfx.session = 3
                elif "time attack" in sname or "time_attack" in sname or "time trial" in sname:
                    gfx.session = 4
                elif "drift" in sname:
                    gfx.session = 5
                elif "drag" in sname:
                    gfx.session = 6
                elif "practice" in sname or "treino" in sname or "cruise" in sname or "free" in sname:
                    gfx.session = 0
                elif evo_s.session == 1:
                    gfx.session = 2  # Race
                elif evo_s.session == 2:
                    gfx.session = 7  # Hotstint
                else:
                    gfx.session = 0  # Practice / Default
            else:
                gfx.session = 0

            gfx.currentTime = _decode_cstr(evo_g.timing_state.current_laptime)[:14]
            gfx.lastTime = _decode_cstr(evo_g.timing_state.last_laptime)[:14]
            gfx.bestTime = _decode_cstr(evo_g.timing_state.best_laptime)[:14]
            gfx.completedLaps = max(0, int(evo_g.total_lap_count))
            gfx.position = max(1, int(evo_g.current_pos)) if evo_g.current_pos > 0 else 1
            gfx.iCurrentTime = max(0, int(evo_g.current_lap_time_ms))
            gfx.iLastTime = max(0, int(evo_g.last_laptime_ms))
            gfx.iBestTime = max(0, int(evo_g.best_laptime_ms))
            gfx.iDeltaLapTime = int(evo_g.delta_time_ms)
            gfx.iEstimatedLapTime = max(0, int(evo_g.predicted_lap_time_ms))
            gfx.isDeltaPositive = 1 if evo_g.delta_time_ms >= 0 else 0
            gfx.isInPit = 1 if evo_g.is_in_pit_box else 0
            gfx.isInPitLane = 1 if evo_g.is_in_pit_lane else 0
            gfx.isValidLap = 1 if evo_g.is_valid_lap else 0
            gfx.normalizedCarPosition = float(evo_g.npos)
            gfx.activeCars = int(evo_g.active_cars)
            gfx.flag = int(evo_g.flag)
            gfx.TC = int(evo_g.electronics.tc_level)
            gfx.TCCut = int(evo_g.electronics.tc_cut_level)
            gfx.ABS = int(evo_g.electronics.abs_level)
            gfx.EngineMap = int(evo_g.electronics.engine_map_level)
            gfx.fuelXLap = float(evo_g.fuel_per_lap or evo_g.fuel_liter_per_lap)
            gfx.fuelEstimatedLaps = float(
                evo_g.fuel_estimated_laps or evo_g.laps_possible_with_fuel
            )
            compound = _decode_cstr(evo_g.tyre_lf.tyre_compound_front) or "Slick"
            gfx.tyreCompound = compound[:32]

            # Copy car coordinates (up to 60 cars)
            for i in range(min(60, max(1, int(evo_g.active_cars)))):
                gfx.carCoordinates[i][0] = evo_g.car_coordinates[i][0]
                gfx.carCoordinates[i][1] = evo_g.car_coordinates[i][1]
                gfx.carCoordinates[i][2] = evo_g.car_coordinates[i][2]

            # Real WGS84 GPS per point when AC EVO static page provides track latitude/longitude
            try:
                if evo_s is not None and (abs(float(evo_s.latitude)) > 1e-6 or abs(float(evo_s.longitude)) > 1e-6):
                    o_lat = float(evo_s.latitude)
                    o_lon = float(evo_s.longitude)
                    cos_o = max(1e-6, math.cos(math.radians(o_lat)))
                    wx = float(evo_g.car_coordinates[0][0])
                    wy = float(evo_g.car_coordinates[0][1])
                    wz = float(evo_g.car_coordinates[0][2])
                    gfx.gpsLat = float(o_lat - wz / 111320.0)
                    gfx.gpsLon = float(o_lon + wx / (111320.0 * cos_o))
                    gfx.gpsAlt = wy
            except Exception:
                pass

            # Fill any missing physics fields from graphics/static
            if phys.brakeBias == 0.0 and evo_g.electronics.brake_bias > 0.0:
                phys.brakeBias = float(evo_g.electronics.brake_bias)
            if phys.airTemp == 0.0:
                if evo_g.air_temperature_c != 0:
                    phys.airTemp = float(evo_g.air_temperature_c)
                elif evo_s is not None:
                    phys.airTemp = float(evo_s.starting_ambient_temperature_c)
            if phys.roadTemp == 0.0 and evo_s is not None:
                phys.roadTemp = float(evo_s.starting_ground_temperature_c)

            # Map SPageFileStaticEvo -> SPageFileStatic
            stat = SPageFileStatic()
            stat.smVersion = "AC EVO"
            stat.acVersion = (
                _decode_cstr(evo_s.ac_evo_version)[:14]
                if evo_s is not None
                else "0.9"
            )
            stat.carModel = _decode_cstr(evo_g.car_model)[:32] or "AC EVO Car"
            if evo_s is not None:
                track_name = _decode_cstr(evo_s.track)
                track_cfg = _decode_cstr(evo_s.track_configuration)
                if track_name and track_cfg and track_cfg.lower() not in track_name.lower() and len(f"{track_name} - {track_cfg}") <= 32:
                    full_track = f"{track_name} - {track_cfg}"
                else:
                    full_track = track_name or "AC EVO Track"
                stat.track = full_track[:32]
                stat.trackSPlineLength = float(evo_s.track_length_m)
            else:
                stat.track = "AC EVO Track"
            stat.playerName = _decode_cstr(evo_g.driver_name)[:32]
            stat.playerSurname = _decode_cstr(evo_g.driver_surname)[:32]
            stat.maxFuel = float(evo_g.max_fuel) if evo_g.max_fuel > 0 else 100.0
            stat.maxTurboBoost = float(evo_g.max_turbo_boost)
            if evo_g.rpm > 500 and evo_g.rpm_percent > 0.08:
                est_max = int(round(evo_g.rpm / evo_g.rpm_percent))
                if 4000 <= est_max <= 22000:
                    self._last_max_rpm = est_max
            stat.maxRpm = self._last_max_rpm
            stat.numberOfSessions = (
                int(evo_s.number_of_sessions) if evo_s is not None else 1
            )
            stat.numCars = max(1, int(evo_g.total_drivers))

            return _ACEVOSnapshot(physics=phys, graphics=gfx, static=stat)
        except Exception:
            self.disconnect()
            return None
