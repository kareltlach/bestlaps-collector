"""
Windows Shared Memory reader for Automobilista 2 (AMS2 / Madness Engine).
Reads $pcars2$ via Win32 OpenFileMappingW(FILE_MAP_READ) and maps live telemetry
into ACCSnapshot so lap_recorder.py works seamlessly for ALL AMS2 tracks and cars.
(Enable 'Project CARS 2' Shared Memory in AMS2 -> Options -> System).
"""

import ctypes
from ctypes import wintypes
import struct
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

STRING_LENGTH_MAX = 64
STORED_PARTICIPANTS_MAX = 64


class AMS2ParticipantInfo(ctypes.Structure):
    _fields_ = [
        ("mIsActive", ctypes.c_bool),
        ("mName", ctypes.c_char * STRING_LENGTH_MAX),
        ("mWorldPosition", ctypes.c_float * 3),
        ("mCurrentLapDistance", ctypes.c_float),
        ("mRacePosition", ctypes.c_uint32),
        ("mLapsCompleted", ctypes.c_uint32),
        ("mCurrentLap", ctypes.c_uint32),
        ("mCurrentSector", ctypes.c_int32),
    ]


class AMS2SharedMemory(ctypes.Structure):
    _fields_ = [
        ("mVersion", ctypes.c_uint32),
        ("mBuildVersionNumber", ctypes.c_uint32),
        ("mGameState", ctypes.c_uint32),
        ("mSessionState", ctypes.c_uint32),
        ("mRaceState", ctypes.c_uint32),
        ("mViewedParticipantIndex", ctypes.c_int32),
        ("mNumParticipants", ctypes.c_int32),
        ("mParticipantInfo", AMS2ParticipantInfo * STORED_PARTICIPANTS_MAX),
        ("mUnfilteredThrottle", ctypes.c_float),
        ("mUnfilteredBrake", ctypes.c_float),
        ("mUnfilteredSteering", ctypes.c_float),
        ("mUnfilteredClutch", ctypes.c_float),
        ("mCarName", ctypes.c_char * STRING_LENGTH_MAX),
        ("mCarClassName", ctypes.c_char * STRING_LENGTH_MAX),
        ("mLapsInEvent", ctypes.c_uint32),
        ("mTrackLocation", ctypes.c_char * STRING_LENGTH_MAX),
        ("mTrackVariation", ctypes.c_char * STRING_LENGTH_MAX),
        ("mTrackLength", ctypes.c_float),
        ("mNumSectors", ctypes.c_int32),
        ("mLapInvalidated", ctypes.c_bool),
        ("mBestLapTime", ctypes.c_float),
        ("mLastLapTime", ctypes.c_float),
        ("mCurrentTime", ctypes.c_float),
        ("mSplitTimeAhead", ctypes.c_float),
        ("mSplitTimeBehind", ctypes.c_float),
        ("mSplitTime", ctypes.c_float),
        ("mEventTimeRemaining", ctypes.c_float),
        ("mPersonalFastestLapTime", ctypes.c_float),
        ("mWorldFastestLapTime", ctypes.c_float),
        ("mCurrentSector1Time", ctypes.c_float),
        ("mCurrentSector2Time", ctypes.c_float),
        ("mCurrentSector3Time", ctypes.c_float),
        ("mFastestSector1Time", ctypes.c_float),
        ("mFastestSector2Time", ctypes.c_float),
        ("mFastestSector3Time", ctypes.c_float),
        ("mPersonalFastestSector1Time", ctypes.c_float),
        ("mPersonalFastestSector2Time", ctypes.c_float),
        ("mPersonalFastestSector3Time", ctypes.c_float),
        ("mWorldFastestSector1Time", ctypes.c_float),
        ("mWorldFastestSector2Time", ctypes.c_float),
        ("mWorldFastestSector3Time", ctypes.c_float),
        ("mHighestFlagColour", ctypes.c_uint32),
        ("mHighestFlagReason", ctypes.c_uint32),
        ("mPitMode", ctypes.c_uint32),
        ("mPitSchedule", ctypes.c_uint32),
        ("mCarFlags", ctypes.c_uint32),
        ("mOilTempCelsius", ctypes.c_float),
        ("mOilPressureKPa", ctypes.c_float),
        ("mWaterTempCelsius", ctypes.c_float),
        ("mWaterPressureKPa", ctypes.c_float),
        ("mFuelPressureKPa", ctypes.c_float),
        ("mFuelLevel", ctypes.c_float),
        ("mFuelCapacity", ctypes.c_float),
        ("mSpeed", ctypes.c_float),
        ("mRpm", ctypes.c_float),
        ("mMaxRPM", ctypes.c_float),
        ("mBrake", ctypes.c_float),
        ("mThrottle", ctypes.c_float),
        ("mClutch", ctypes.c_float),
        ("mSteering", ctypes.c_float),
        ("mGear", ctypes.c_int32),
        ("mNumGears", ctypes.c_int32),
        ("mOdometerKM", ctypes.c_float),
        ("mAntiLockActive", ctypes.c_bool),
        ("mLastOpponentCollisionIndex", ctypes.c_int32),
        ("mLastOpponentCollisionMagnitude", ctypes.c_float),
        ("mBoostActive", ctypes.c_bool),
        ("mBoostAmount", ctypes.c_float),
        ("mOrientation", ctypes.c_float * 3),
        ("mLocalVelocity", ctypes.c_float * 3),
        ("mWorldVelocity", ctypes.c_float * 3),
        ("mAngularVelocity", ctypes.c_float * 3),
        ("mLocalAcceleration", ctypes.c_float * 3),
        ("mWorldAcceleration", ctypes.c_float * 3),
        ("mExtentsCentre", ctypes.c_float * 3),
        ("mTyreFlags", ctypes.c_uint32 * 4),
        ("mTerrain", ctypes.c_uint32 * 4),
        ("mTyreY", ctypes.c_float * 4),
        ("mTyreRPS", ctypes.c_float * 4),
        ("mTyreSlipSpeed", ctypes.c_float * 4),
        ("mTyreTemp", ctypes.c_float * 4),
        ("mTyreGrip", ctypes.c_float * 4),
        ("mTyreHeightAboveGround", ctypes.c_float * 4),
        ("mTyreLateralStiffness", ctypes.c_float * 4),
        ("mTyreWear", ctypes.c_float * 4),
        ("mBrakeDamage", ctypes.c_float * 4),
        ("mSuspensionDamage", ctypes.c_float * 4),
        ("mBrakeTempCelsius", ctypes.c_float * 4),
        ("mTyreTreadTemp", ctypes.c_float * 4),
        ("mTyreLayerTemp", ctypes.c_float * 4),
        ("mTyreCarcassTemp", ctypes.c_float * 4),
        ("mTyreRimTemp", ctypes.c_float * 4),
        ("mTyreInternalAirTemp", ctypes.c_float * 4),
        ("mCrashState", ctypes.c_uint32),
        ("mAeroDamage", ctypes.c_float),
        ("mEngineDamage", ctypes.c_float),
        ("mAmbientTemperature", ctypes.c_float),
        ("mTrackTemperature", ctypes.c_float),
        ("mRainDensity", ctypes.c_float),
        ("mWindSpeed", ctypes.c_float),
        ("mWindDirectionX", ctypes.c_float),
        ("mWindDirectionY", ctypes.c_float),
        ("mCloudBrightness", ctypes.c_float),
    ]


class AMS2SharedMemoryReader:
    MEMMAP_NAME = "$pcars2$"

    def __init__(self) -> None:
        self._handle: Optional[int] = None
        self._view: Optional[int] = None

    def _open(self) -> bool:
        if self._view:
            return True
        handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, self.MEMMAP_NAME)
        if not handle:
            return False
        view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, ctypes.sizeof(AMS2SharedMemory))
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

    def read(self):
        if not self._open():
            return None

        try:
            buf = (ctypes.c_char * ctypes.sizeof(AMS2SharedMemory)).from_address(self._view)
            mem = AMS2SharedMemory.from_buffer_copy(buf)

            # mGameState: 2 = GAME_INGAME_PLAYING, 3 = GAME_INGAME_PAUSED
            if mem.mVersion == 0 or mem.mGameState < 2:
                return None

            from acc_reader import ACCSnapshot

            physics = SPageFilePhysics()
            graphics = SPageFileGraphic()
            static = SPageFileStatic()

            # Core driving telemetry
            physics.speedKmh = max(0.0, float(mem.mSpeed) * 3.6)
            physics.rpms = max(0, int(mem.mRpm))
            # AMS2 gear: -1=R, 0=N, 1=1st... -> ACC convention: 0=R, 1=N, 2=1st...
            physics.gear = max(0, int(mem.mGear) + 1)
            physics.gas = max(0.0, min(1.0, float(mem.mThrottle)))
            physics.brake = max(0.0, min(1.0, float(mem.mBrake)))
            physics.steerAngle = max(-1.0, min(1.0, float(mem.mSteering)))
            physics.abs = 1.0 if mem.mAntiLockActive else 0.0
            physics.tc = 0.0

            # G-forces (m/s^2 -> G)
            physics.accG[0] = float(mem.mLocalAcceleration[0]) / 9.80665
            physics.accG[1] = float(mem.mLocalAcceleration[1]) / 9.80665
            physics.accG[2] = float(mem.mLocalAcceleration[2]) / 9.80665

            # Temperatures & Fuel (mFuelLevel is 0..1 fraction of mFuelCapacity in liters)
            physics.airTemp = float(mem.mAmbientTemperature)
            physics.roadTemp = float(mem.mTrackTemperature)
            physics.fuel = max(0.0, float(mem.mFuelLevel) * float(mem.mFuelCapacity))

            # Tyres (FL, FR, RL, RR) + native terrain off-track count
            # pCARS2/AMS2 eTerrain: 0..7=road/tarmac/kerbs, >=8=grass/gravel/sand/mud/dirt/off-track
            tyres_out = 0
            for i in range(4):
                temp_c = float(mem.mTyreTemp[i])
                if temp_c > 200.0:
                    temp_c -= 273.15  # Handle Kelvin if reported
                physics.tyreCoreTemperature[i] = max(0.0, temp_c)
                physics.tyreWear[i] = max(0.0, min(1.0, 1.0 - float(mem.mTyreWear[i])))
                physics.wheelPressure[i] = 0.0  # AMS2 base struct does not expose hot PSI
                if int(mem.mTerrain[i]) >= 8:
                    tyres_out += 1
            physics.numberOfTyresOut = tyres_out

            # Session / Lap / Coordinates
            idx = mem.mViewedParticipantIndex
            if idx < 0 or idx >= STORED_PARTICIPANTS_MAX:
                idx = 0
            p = mem.mParticipantInfo[idx]

            graphics.status = 2 if mem.mGameState == 2 else 1
            # Map AMS2 mSessionState -> AC_SESSION_TYPE (0=Practice, 1=Qualify, 2=Race, 4=Time Attack)
            ams2_sess_map = {1: 0, 2: 0, 3: 1, 4: 2, 5: 2, 6: 4}
            graphics.session = ams2_sess_map.get(int(mem.mSessionState), -1)
            graphics.isInPit = 1 if mem.mPitMode > 0 else 0
            graphics.completedLaps = max(0, int(p.mLapsCompleted))
            graphics.iCurrentTime = max(0, int(float(mem.mCurrentTime) * 1000.0)) if mem.mCurrentTime > 0 else 0
            graphics.iLastTime = max(0, int(float(mem.mLastLapTime) * 1000.0)) if mem.mLastLapTime > 0 else 0
            track_len = max(1.0, float(mem.mTrackLength))
            graphics.distanceTraveled = max(0.0, float(p.mCurrentLapDistance))
            graphics.normalizedCarPosition = max(0.0, min(1.0, graphics.distanceTraveled / track_len))
            graphics.isValidLap = 0 if mem.mLapInvalidated else 1

            graphics.carCoordinates[0][0] = float(p.mWorldPosition[0])
            graphics.carCoordinates[0][1] = float(p.mWorldPosition[1])
            graphics.carCoordinates[0][2] = float(p.mWorldPosition[2])

            track_loc = bytes(mem.mTrackLocation).split(b"\x00", 1)[0].decode("latin-1", errors="ignore").strip()
            track_var = bytes(mem.mTrackVariation).split(b"\x00", 1)[0].decode("latin-1", errors="ignore").strip()
            car_name = bytes(mem.mCarName).split(b"\x00", 1)[0].decode("latin-1", errors="ignore").strip()

            full_track = f"{track_loc} {track_var}".strip() if track_var and track_var.lower() not in track_loc.lower() else track_loc
            static.track = (full_track or "AMS2 Track")[:32]
            static.carModel = (car_name or "AMS2 Car")[:32]
            static.trackSPlineLength = track_len

            return ACCSnapshot(physics=physics, graphics=graphics, static=static)
        except Exception:
            self.close()
            return None
