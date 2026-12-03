"""
Windows Shared Memory reader for Le Mans Ultimate (LMU) / rFactor 2.
Reads $rFactor2SMMP_Telemetry$ and $rFactor2SMMP_Scoring$ via OpenFileMappingW
and maps them into ACCSnapshot so lap_recorder.py works seamlessly for LMU.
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


class rF2Vec3(ctypes.Structure):
    _pack_ = 4
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double), ("z", ctypes.c_double)]


class rF2Wheel(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mSuspensionDeflection", ctypes.c_double),
        ("mRideHeight", ctypes.c_double),
        ("mSuspForce", ctypes.c_double),
        ("mBrakeTemp", ctypes.c_double),
        ("mBrakePressure", ctypes.c_double),
        ("mRotation", ctypes.c_double),
        ("mLateralPatchVel", ctypes.c_double),
        ("mLongitudinalPatchVel", ctypes.c_double),
        ("mLateralGroundVel", ctypes.c_double),
        ("mLongitudinalGroundVel", ctypes.c_double),
        ("mCamber", ctypes.c_double),
        ("mLateralForce", ctypes.c_double),
        ("mLongitudinalForce", ctypes.c_double),
        ("mTireLoad", ctypes.c_double),
        ("mGripFract", ctypes.c_double),
        ("mPressure", ctypes.c_double),        # kPa
        ("mTemperature", ctypes.c_double * 3), # Kelvin [I, M, O]
        ("mWear", ctypes.c_double),            # 0.0..1.0
        ("mTerrainName", ctypes.c_char * 16),
        ("mSurfaceType", ctypes.c_ubyte),
        ("mFlat", ctypes.c_ubyte),
        ("mDetached", ctypes.c_ubyte),
        ("mStaticUndeflectedRadius", ctypes.c_ubyte),
        ("mVerticalTireDeflection", ctypes.c_double),
        ("mWheelYLocation", ctypes.c_double),
        ("mToe", ctypes.c_double),
        ("mTireCarcassTemperature", ctypes.c_double),
        ("mTireInnerLayerTemperature", ctypes.c_double * 3),
        ("mExpansion", ctypes.c_ubyte * 24),
    ]


class rF2VehicleTelemetry(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mID", ctypes.c_int32),
        ("mDeltaTime", ctypes.c_double),
        ("mElapsedTime", ctypes.c_double),
        ("mLapNumber", ctypes.c_int32),
        ("mLapStartET", ctypes.c_double),
        ("mVehicleName", ctypes.c_char * 64),
        ("mTrackName", ctypes.c_char * 64),
        ("mPos", rF2Vec3),
        ("mLocalVel", rF2Vec3),
        ("mLocalAccel", rF2Vec3),
        ("mOri", rF2Vec3 * 3),
        ("mLocalRot", rF2Vec3),
        ("mLocalRotAccel", rF2Vec3),
        ("mGear", ctypes.c_int32),
        ("mEngineRPM", ctypes.c_double),
        ("mEngineWaterTemp", ctypes.c_double),
        ("mEngineOilTemp", ctypes.c_double),
        ("mClutchRPM", ctypes.c_double),
        ("mUnfilteredThrottle", ctypes.c_double),
        ("mUnfilteredBrake", ctypes.c_double),
        ("mUnfilteredSteering", ctypes.c_double),
        ("mUnfilteredClutch", ctypes.c_double),
        ("mFilteredThrottle", ctypes.c_double),
        ("mFilteredBrake", ctypes.c_double),
        ("mFilteredSteering", ctypes.c_double),
        ("mFilteredClutch", ctypes.c_double),
        ("mSteeringShaftTorque", ctypes.c_double),
        ("mFront3rdDeflection", ctypes.c_double),
        ("mRear3rdDeflection", ctypes.c_double),
        ("mFrontWingHeight", ctypes.c_double),
        ("mFrontRideHeight", ctypes.c_double),
        ("mRearRideHeight", ctypes.c_double),
        ("mDrag", ctypes.c_double),
        ("mFrontDownforce", ctypes.c_double),
        ("mRearDownforce", ctypes.c_double),
        ("mFuel", ctypes.c_double),
        ("mEngineMaxRPM", ctypes.c_double),
        ("mScheduledStops", ctypes.c_ubyte),
        ("mOverheating", ctypes.c_ubyte),
        ("mDetached", ctypes.c_ubyte),
        ("mHeadlights", ctypes.c_ubyte),
        ("mDentSeverity", ctypes.c_ubyte * 8),
        ("mLastImpactET", ctypes.c_double),
        ("mLastImpactMagnitude", ctypes.c_double),
        ("mLastImpactPos", rF2Vec3),
        ("mEngineTorque", ctypes.c_double),
        ("mCurrentSector", ctypes.c_int32),
        ("mSpeedLimiter", ctypes.c_ubyte),
        ("mMaxGears", ctypes.c_ubyte),
        ("mFrontTireCompoundIndex", ctypes.c_ubyte),
        ("mRearTireCompoundIndex", ctypes.c_ubyte),
        ("mFuelCapacity", ctypes.c_double),
        ("mFrontFlapActivated", ctypes.c_ubyte),
        ("mRearFlapActivated", ctypes.c_ubyte),
        ("mRearFlapLegalStatus", ctypes.c_ubyte),
        ("mIgnitionStarter", ctypes.c_ubyte),
        ("mFrontTireCompoundName", ctypes.c_char * 18),
        ("mRearTireCompoundName", ctypes.c_char * 18),
        ("mSpeedLimiterAvailable", ctypes.c_ubyte),
        ("mAntiStallActivated", ctypes.c_ubyte),
        ("mUnused", ctypes.c_ubyte * 2),
        ("mVisualSteeringWheelRange", ctypes.c_float),
        ("mRearBrakeBias", ctypes.c_double),
        ("mTurboBoostPressure", ctypes.c_double),
        ("mPhysicsToGraphicsOffset", ctypes.c_float * 3),
        ("mPhysicalSteeringWheelRange", ctypes.c_float),
        ("mExpansion", ctypes.c_ubyte * 152),
        ("mWheels", rF2Wheel * 4),
    ]


class rF2Telemetry(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mVersionUpdateBegin", ctypes.c_uint32),
        ("mVersionUpdateEnd", ctypes.c_uint32),
        ("mBytesUpdatedHint", ctypes.c_int32),
        ("mNumVehicles", ctypes.c_int32),
        ("mVehicles", rF2VehicleTelemetry * 128),
    ]


class rF2ScoringInfo(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mTrackName", ctypes.c_char * 64),
        ("mSession", ctypes.c_int32),
        ("mCurrentET", ctypes.c_double),
        ("mEndET", ctypes.c_double),
        ("mMaxLaps", ctypes.c_int32),
        ("mLapDist", ctypes.c_double),
        ("mResultsStreamPointer", ctypes.c_ubyte * 8),
        ("mNumVehicles", ctypes.c_int32),
        ("mGamePhase", ctypes.c_ubyte),
        ("mYellowFlagState", ctypes.c_byte),
        ("mSectorFlag", ctypes.c_byte * 3),
        ("mStartLight", ctypes.c_ubyte),
        ("mNumRedLights", ctypes.c_ubyte),
        ("mInRealtime", ctypes.c_ubyte),
        ("mPlayerName", ctypes.c_char * 32),
        ("mPlrFileName", ctypes.c_char * 64),
        ("mDarkCloud", ctypes.c_double),
        ("mRaining", ctypes.c_double),
        ("mAmbientTemp", ctypes.c_double),
        ("mTrackTemp", ctypes.c_double),
        ("mWind", rF2Vec3),
        ("mMinPathWetness", ctypes.c_double),
        ("mMaxPathWetness", ctypes.c_double),
        ("mGameMode", ctypes.c_ubyte),
        ("mIsPasswordProtected", ctypes.c_ubyte),
        ("mServerPort", ctypes.c_uint16),
        ("mServerPublicIP", ctypes.c_uint32),
        ("mMaxPlayers", ctypes.c_int32),
        ("mServerName", ctypes.c_char * 32),
        ("mStartET", ctypes.c_float),
        ("mAvgPathWetness", ctypes.c_double),
        ("mExpansion", ctypes.c_ubyte * 200),
        ("mVehiclePointer", ctypes.c_ubyte * 8),
    ]


class rF2VehicleScoring(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mID", ctypes.c_int32),
        ("mDriverName", ctypes.c_char * 32),
        ("mVehicleName", ctypes.c_char * 64),
        ("mTotalLaps", ctypes.c_int16),
        ("mSector", ctypes.c_byte),
        ("mFinishStatus", ctypes.c_byte),
        ("mLapDist", ctypes.c_double),
        ("mPathLateral", ctypes.c_double),
        ("mTrackEdge", ctypes.c_double),
        ("mBestSector1", ctypes.c_double),
        ("mBestSector2", ctypes.c_double),
        ("mBestLapTime", ctypes.c_double),
        ("mLastSector1", ctypes.c_double),
        ("mLastSector2", ctypes.c_double),
        ("mLastLapTime", ctypes.c_double),
        ("mCurSector1", ctypes.c_double),
        ("mCurSector2", ctypes.c_double),
        ("mNumPitstops", ctypes.c_int16),
        ("mNumPenalties", ctypes.c_int16),
        ("mIsPlayer", ctypes.c_ubyte),
        ("mControl", ctypes.c_byte),
        ("mInPits", ctypes.c_ubyte),
        ("mPlace", ctypes.c_ubyte),
        ("mVehicleClass", ctypes.c_char * 32),
        ("mTimeBehindNext", ctypes.c_double),
        ("mLapsBehindNext", ctypes.c_int32),
        ("mTimeBehindLeader", ctypes.c_double),
        ("mLapsBehindLeader", ctypes.c_int32),
        ("mLapStartET", ctypes.c_double),
        ("mPos", rF2Vec3),
        ("mLocalVel", rF2Vec3),
        ("mLocalAccel", rF2Vec3),
        ("mOri", rF2Vec3 * 3),
        ("mLocalRot", rF2Vec3),
        ("mLocalRotAccel", rF2Vec3),
        ("mHeadlights", ctypes.c_ubyte),
        ("mPitState", ctypes.c_ubyte),
        ("mServerScored", ctypes.c_ubyte),
        ("mIndividualPhase", ctypes.c_ubyte),
        ("mQualification", ctypes.c_int32),
        ("mTimeIntoLap", ctypes.c_double),
        ("mEstimatedLapTime", ctypes.c_double),
        ("mPitGroup", ctypes.c_char * 24),
        ("mFlag", ctypes.c_ubyte),
        ("mUnderYellow", ctypes.c_ubyte),
        ("mCountLapFlag", ctypes.c_ubyte),
        ("mInGarageStall", ctypes.c_ubyte),
        ("mUpgradePack", ctypes.c_ubyte * 16),
        ("mPitLapDist", ctypes.c_float),
        ("mBestLapSector1", ctypes.c_float),
        ("mBestLapSector2", ctypes.c_float),
        ("mExpansion", ctypes.c_ubyte * 48),
    ]


class rF2Scoring(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mVersionUpdateBegin", ctypes.c_uint32),
        ("mVersionUpdateEnd", ctypes.c_uint32),
        ("mBytesUpdatedHint", ctypes.c_int32),
        ("mScoringInfo", rF2ScoringInfo),
        ("mVehicles", rF2VehicleScoring * 128),
    ]


class LMUSharedMemoryReader:
    """Reads LMU / rFactor 2 Shared Memory ($rFactor2SMMP_Telemetry$ + $rFactor2SMMP_Scoring$)."""

    def __init__(self) -> None:
        self._handle: Optional[int] = None
        self._view: Optional[int] = None
        self._size = ctypes.sizeof(rF2Telemetry)
        self._scoring_handle: Optional[int] = None
        self._scoring_view: Optional[int] = None
        self._scoring_size = ctypes.sizeof(rF2Scoring)
        self._last_ver: int = -1
        self._stale_ticks: int = 0
        self._tracked_lap: int = -1
        self._lap_invalidated: bool = False
        self._last_penalties: int = 0

    def _ensure_open(self) -> bool:
        if not self._view:
            handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, "$rFactor2SMMP_Telemetry$")
            if not handle:
                return False
            view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, self._size)
            if not view:
                kernel32.CloseHandle(handle)
                return False
            self._handle = handle
            self._view = view

        if not self._scoring_view:
            s_handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, "$rFactor2SMMP_Scoring$")
            if s_handle:
                s_view = kernel32.MapViewOfFile(s_handle, FILE_MAP_READ, 0, 0, self._scoring_size)
                if s_view:
                    self._scoring_handle = s_handle
                    self._scoring_view = s_view
                else:
                    kernel32.CloseHandle(s_handle)
        return True

    def close(self) -> None:
        if self._view:
            kernel32.UnmapViewOfFile(self._view)
            self._view = None
        if self._handle:
            kernel32.CloseHandle(self._handle)
            self._handle = None
        if self._scoring_view:
            kernel32.UnmapViewOfFile(self._scoring_view)
            self._scoring_view = None
        if self._scoring_handle:
            kernel32.CloseHandle(self._scoring_handle)
            self._scoring_handle = None

    def read(self):
        if not self._ensure_open():
            return None
        try:
            buf = (ctypes.c_char * self._size).from_address(self._view)
            telem = rF2Telemetry.from_buffer_copy(buf)
            ver = int(telem.mVersionUpdateEnd)
            if ver == self._last_ver:
                self._stale_ticks += 1
                if self._stale_ticks > 250:
                    self._stale_ticks = 0
                    self._last_ver = -1
                    self.close()
                    return None
            else:
                self._last_ver = ver
                self._stale_ticks = 0

            num_veh = int(telem.mNumVehicles)
            if num_veh <= 0 or num_veh > 128:
                return None

            # Find player vehicle via $rFactor2SMMP_Scoring$ (mIsPlayer == 1)
            player_id: Optional[int] = None
            in_pits = 0
            air_temp = 0.0
            road_temp = 0.0
            lap_dist_total = 0.0
            player_lap_dist = 0.0
            last_lap_ms = 0
            scoring_lap_invalid = False
            mapped_session = -1
            if self._scoring_view:
                try:
                    s_buf = (ctypes.c_char * self._scoring_size).from_address(self._scoring_view)
                    scoring = rF2Scoring.from_buffer_copy(s_buf)
                    info = scoring.mScoringInfo
                    if -20.0 < info.mAmbientTemp < 80.0:
                        air_temp = float(info.mAmbientTemp)
                    if -20.0 < info.mTrackTemp < 95.0:
                        road_temp = float(info.mTrackTemp)
                    if info.mLapDist > 100.0:
                        lap_dist_total = float(info.mLapDist)
                    raw_lmu_sess = int(info.mSession)
                    if raw_lmu_sess in (0, 1, 2, 3, 4, 9):
                        mapped_session = 0  # Practice / Test / Warmup
                    elif raw_lmu_sess in (5, 6, 7, 8):
                        mapped_session = 1  # Qualify
                    elif raw_lmu_sess >= 10:
                        mapped_session = 2  # Race
                    else:
                        mapped_session = -1
                    s_num = min(128, max(0, int(info.mNumVehicles)))
                    for i in range(s_num):
                        sv = scoring.mVehicles[i]
                        if sv.mIsPlayer == 1:
                            player_id = int(sv.mID)
                            in_pits = 1 if (sv.mInPits or sv.mInGarageStall) else 0
                            player_lap_dist = float(sv.mLapDist)
                            if sv.mLastLapTime > 1.0:
                                last_lap_ms = int(sv.mLastLapTime * 1000.0)
                            # mCountLapFlag: 0=do not count lap (invalid/cut), 1=count lap but not time, 2=count lap & time
                            if int(sv.mCountLapFlag) == 0 and int(sv.mTotalLaps) >= 0:
                                scoring_lap_invalid = True
                            pen = int(sv.mNumPenalties)
                            if pen > self._last_penalties:
                                scoring_lap_invalid = True
                            self._last_penalties = pen
                            break
                except Exception:
                    pass

            v = None
            if player_id is not None:
                for i in range(num_veh):
                    if int(telem.mVehicles[i].mID) == player_id:
                        v = telem.mVehicles[i]
                        break

            # Fallback if scoring wasn't matched: pick the car with active engine/movement
            if v is None:
                best_idx = 0
                best_score = -1.0
                for i in range(num_veh):
                    cand = telem.mVehicles[i]
                    spd = math.sqrt(cand.mLocalVel.x ** 2 + cand.mLocalVel.y ** 2 + cand.mLocalVel.z ** 2)
                    score = spd * 10.0 + float(cand.mEngineRPM) * 0.01
                    if score > best_score:
                        best_score = score
                        best_idx = i
                v = telem.mVehicles[best_idx]
        except Exception:
            self.close()
            return None

        from acc_reader import ACCSnapshot

        p = SPageFilePhysics()
        g = SPageFileGraphic()
        s = SPageFileStatic()

        spd_ms = math.sqrt(v.mLocalVel.x ** 2 + v.mLocalVel.y ** 2 + v.mLocalVel.z ** 2)
        p.speedKmh = float(spd_ms * 3.6)
        p.gas = float(max(0.0, min(1.0, v.mUnfilteredThrottle)))
        p.brake = float(max(0.0, min(1.0, v.mUnfilteredBrake)))
        p.steerAngle = float(v.mUnfilteredSteering)
        p.gear = int(v.mGear) + 1  # rF2: -1=R, 0=N, 1=1st -> ACC: 0=R, 1=N, 2=1st
        p.rpms = int(max(0.0, v.mEngineRPM))
        p.fuel = float(max(0.0, v.mFuel))
        p.airTemp = float(air_temp)
        p.roadTemp = float(road_temp)
        p.accG[0] = float(v.mLocalAccel.x / 9.81)
        p.accG[2] = float(v.mLocalAccel.z / 9.81)

        for i in range(4):
            w = v.mWheels[i]
            p.wheelPressure[i] = float(w.mPressure * 0.145038) if w.mPressure > 10.0 else 0.0  # kPa -> PSI
            avg_k = (w.mTemperature[0] + w.mTemperature[1] + w.mTemperature[2]) / 3.0
            p.tyreCoreTemperature[i] = float(max(0.0, avg_k - 273.15)) if avg_k > 100 else 0.0
            p.tyreWear[i] = float(w.mWear)

        cur_lap = int(v.mLapNumber)
        if cur_lap != self._tracked_lap:
            self._tracked_lap = cur_lap
            self._lap_invalidated = False

        # Use only official LMU scoring invalidation flags
        if scoring_lap_invalid:
            self._lap_invalidated = True

        g.status = 2  # AC_LIVE
        g.session = mapped_session
        g.isInPit = 0
        g.completedLaps = cur_lap
        g.iCurrentTime = int(max(0.0, (v.mElapsedTime - v.mLapStartET) * 1000.0))
        if last_lap_ms > 0:
            g.iLastTime = last_lap_ms
        if lap_dist_total > 100.0:
            g.normalizedCarPosition = float(max(0.0, min(1.0, player_lap_dist / lap_dist_total)))
            s.trackSPlineLength = float(lap_dist_total)
        g.isValidLap = 0 if self._lap_invalidated else 1
        g.carCoordinates[0][0] = float(v.mPos.x)
        g.carCoordinates[0][1] = float(v.mPos.y)
        g.carCoordinates[0][2] = float(v.mPos.z)

        track_name = v.mTrackName.decode("utf-8", errors="ignore").strip("\x00").strip()
        car_name = v.mVehicleName.decode("utf-8", errors="ignore").strip("\x00").strip()
        s.track = track_name or "LMU_TRACK"
        s.carModel = car_name or "LMU_CAR"

        return ACCSnapshot(physics=p, graphics=g, static=s)
