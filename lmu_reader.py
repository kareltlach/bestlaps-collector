"""
Windows Shared Memory reader for Le Mans Ultimate (LMU) and rFactor 2.

Supports TWO interfaces automatically:
  1. PRIMARY: Native LMU Shared Memory ("LMU_Data", Studio 397 SDK 2025/2026)
     - Works out-of-the-box with zero third-party plugins!
     - Exposes full WEC/ELMS telemetry (Hypercar, LMP2, LMGT3, GTE), native
       mLapInvalidated, mVehicleModel, TC/ABS, brake/tyre/suspension, hybrid/ERS.
  2. FALLBACK: Legacy rFactor 2 Shared Memory Plugin
     ("$rFactor2SMMP_Telemetry$" + "$rFactor2SMMP_Scoring$")
     - Seamless compatibility for rFactor 2 or legacy LMU plugin setups.

Maps all channels into ACCSnapshot so lap_recorder.py, incident_detector.py,
and all BESTLAPS modules work identically across every LMU track and car.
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


def _decode_cstr(raw: bytes) -> str:
    """Safely decode a null-terminated C string (UTF-8 / Latin-1 fallback)."""
    if not raw:
        return ""
    nul = raw.find(b"\x00")
    if nul != -1:
        raw = raw[:nul]
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="ignore").strip()


# ==============================================================================
# PART 1: NATIVE LMU SHARED MEMORY ("LMU_Data") - Official Studio 397 SDK
# Reference: Le Mans Ultimate\Support\SharedMemoryInterface\
#            InternalsPlugin.hpp (#pragma pack(push, 4)) +
#            SharedMemoryInterface.hpp (default 64-bit MSVC packing)
# ==============================================================================

class LMUVec3(ctypes.Structure):
    _pack_ = 4
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double), ("z", ctypes.c_double)]


class LMUTelemWheelV01(ctypes.Structure):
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
        ("mPressure", ctypes.c_double),                   # kPa
        ("mTemperature", ctypes.c_double * 3),            # Kelvin [L, C, R]
        ("mWear", ctypes.c_double),                       # 0.0..1.0
        ("mTerrainName", ctypes.c_char * 16),
        ("mSurfaceType", ctypes.c_ubyte),
        ("mFlat", ctypes.c_bool),
        ("mDetached", ctypes.c_bool),
        ("mStaticUndeflectedRadius", ctypes.c_ubyte),
        ("mVerticalTireDeflection", ctypes.c_double),
        ("mWheelYLocation", ctypes.c_double),
        ("mToe", ctypes.c_double),
        ("mTireCarcassTemperature", ctypes.c_double),
        ("mTireInnerLayerTemperature", ctypes.c_double * 3),
        ("mOptimalTemp", ctypes.c_float),
        ("mCompoundIndex", ctypes.c_ubyte),
        ("mCompoundType", ctypes.c_ubyte),
        ("mExpansion", ctypes.c_ubyte * 18),
    ]


class LMUTelemInfoV01(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mID", ctypes.c_int32),
        ("mDeltaTime", ctypes.c_double),
        ("mElapsedTime", ctypes.c_double),
        ("mLapNumber", ctypes.c_int32),
        ("mLapStartET", ctypes.c_double),
        ("mVehicleName", ctypes.c_char * 64),
        ("mTrackName", ctypes.c_char * 64),
        ("mPos", LMUVec3),
        ("mLocalVel", LMUVec3),
        ("mLocalAccel", LMUVec3),
        ("mOri", LMUVec3 * 3),
        ("mLocalRot", LMUVec3),
        ("mLocalRotAccel", LMUVec3),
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
        ("mOverheating", ctypes.c_bool),
        ("mDetached", ctypes.c_bool),
        ("mHeadlights", ctypes.c_bool),
        ("mDentSeverity", ctypes.c_ubyte * 8),
        ("mLastImpactET", ctypes.c_double),
        ("mLastImpactMagnitude", ctypes.c_double),
        ("mLastImpactPos", LMUVec3),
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
        ("mDeltaBest", ctypes.c_double),
        ("mBatteryChargeFraction", ctypes.c_double),
        ("mElectricBoostMotorTorque", ctypes.c_double),
        ("mElectricBoostMotorRPM", ctypes.c_double),
        ("mElectricBoostMotorTemperature", ctypes.c_double),
        ("mElectricBoostWaterTemperature", ctypes.c_double),
        ("mElectricBoostMotorState", ctypes.c_ubyte),
        ("mLapInvalidated", ctypes.c_bool),
        ("mABSActive", ctypes.c_bool),
        ("mTCActive", ctypes.c_bool),
        ("mSpeedLimiterActive", ctypes.c_bool),
        ("mWiperState", ctypes.c_uint8),
        ("mTC", ctypes.c_uint8),
        ("mTCMax", ctypes.c_uint8),
        ("mTCSlip", ctypes.c_uint8),
        ("mTCSlipMax", ctypes.c_uint8),
        ("mTCCut", ctypes.c_uint8),
        ("mTCCutMax", ctypes.c_uint8),
        ("mABS", ctypes.c_uint8),
        ("mABSMax", ctypes.c_uint8),
        ("mMotorMap", ctypes.c_uint8),
        ("mMotorMapMax", ctypes.c_uint8),
        ("mMigration", ctypes.c_uint8),
        ("mMigrationMax", ctypes.c_uint8),
        ("mFrontAntiSway", ctypes.c_uint8),
        ("mFrontAntiSwayMax", ctypes.c_uint8),
        ("mRearAntiSway", ctypes.c_uint8),
        ("mRearAntiSwayMax", ctypes.c_uint8),
        ("mLiftAndCoastProgress", ctypes.c_uint8),
        ("mTrackLimitsSteps", ctypes.c_uint8),
        ("mRegen", ctypes.c_float),
        ("mSoC", ctypes.c_float),
        ("mVirtualEnergy", ctypes.c_float),
        ("mTimeGapCarAhead", ctypes.c_float),
        ("mTimeGapCarBehind", ctypes.c_float),
        ("mTimeGapPlaceAhead", ctypes.c_float),
        ("mTimeGapPlaceBehind", ctypes.c_float),
        ("mVehicleModel", ctypes.c_char * 30),
        ("mVehicleClass", ctypes.c_uint8),
        ("mVehicleChampionship", ctypes.c_uint8),
        ("mExpansion", ctypes.c_ubyte * 20),
        ("mWheel", LMUTelemWheelV01 * 4),
    ]


class LMUVehicleScoringInfoV01(ctypes.Structure):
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
        ("mIsPlayer", ctypes.c_bool),
        ("mControl", ctypes.c_byte),
        ("mInPits", ctypes.c_bool),
        ("mPlace", ctypes.c_ubyte),
        ("mVehicleClass", ctypes.c_char * 32),
        ("mTimeBehindNext", ctypes.c_double),
        ("mLapsBehindNext", ctypes.c_int32),
        ("mTimeBehindLeader", ctypes.c_double),
        ("mLapsBehindLeader", ctypes.c_int32),
        ("mLapStartET", ctypes.c_double),
        ("mPos", LMUVec3),
        ("mLocalVel", LMUVec3),
        ("mLocalAccel", LMUVec3),
        ("mOri", LMUVec3 * 3),
        ("mLocalRot", LMUVec3),
        ("mLocalRotAccel", LMUVec3),
        ("mHeadlights", ctypes.c_ubyte),
        ("mPitState", ctypes.c_ubyte),
        ("mServerScored", ctypes.c_ubyte),
        ("mIndividualPhase", ctypes.c_ubyte),
        ("mQualification", ctypes.c_int32),
        ("mTimeIntoLap", ctypes.c_double),
        ("mEstimatedLapTime", ctypes.c_double),
        ("mPitGroup", ctypes.c_char * 24),
        ("mFlag", ctypes.c_ubyte),
        ("mUnderYellow", ctypes.c_bool),
        ("mCountLapFlag", ctypes.c_ubyte),
        ("mInGarageStall", ctypes.c_bool),
        ("mUpgradePack", ctypes.c_ubyte * 16),
        ("mPitLapDist", ctypes.c_float),
        ("mBestLapSector1", ctypes.c_float),
        ("mBestLapSector2", ctypes.c_float),
        ("mSteamID", ctypes.c_uint64),
        ("mVehFilename", ctypes.c_char * 32),
        ("mAttackMode", ctypes.c_int16),
        ("mFuelFraction", ctypes.c_ubyte),
        ("mDRSState", ctypes.c_bool),
        ("mExpansion", ctypes.c_ubyte * 4),
    ]


class LMUScoringInfoV01(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mTrackName", ctypes.c_char * 64),
        ("mSession", ctypes.c_int32),
        ("mCurrentET", ctypes.c_double),
        ("mEndET", ctypes.c_double),
        ("mMaxLaps", ctypes.c_int32),
        ("mLapDist", ctypes.c_double),
        ("mResultsStream", ctypes.c_void_p),
        ("mNumVehicles", ctypes.c_int32),
        ("mGamePhase", ctypes.c_ubyte),
        ("mYellowFlagState", ctypes.c_byte),
        ("mSectorFlag", ctypes.c_byte * 3),
        ("mStartLight", ctypes.c_ubyte),
        ("mNumRedLights", ctypes.c_ubyte),
        ("mInRealtime", ctypes.c_bool),
        ("mPlayerName", ctypes.c_char * 32),
        ("mPlrFileName", ctypes.c_char * 64),
        ("mDarkCloud", ctypes.c_double),
        ("mRaining", ctypes.c_double),
        ("mAmbientTemp", ctypes.c_double),
        ("mTrackTemp", ctypes.c_double),
        ("mWind", LMUVec3),
        ("mMinPathWetness", ctypes.c_double),
        ("mMaxPathWetness", ctypes.c_double),
        ("mGameMode", ctypes.c_ubyte),
        ("mIsPasswordProtected", ctypes.c_bool),
        ("mServerPort", ctypes.c_uint16),
        ("mServerPublicIP", ctypes.c_uint32),
        ("mMaxPlayers", ctypes.c_int32),
        ("mServerName", ctypes.c_char * 32),
        ("mStartET", ctypes.c_float),
        ("mAvgPathWetness", ctypes.c_double),
        ("mSessionTimeRemaining", ctypes.c_float),
        ("mTimeOfDay", ctypes.c_float),
        ("mIsFixedSetup", ctypes.c_bool),
        ("mTrackGripLevel", ctypes.c_uint8),
        ("mCloudCoverage", ctypes.c_uint8),
        ("mTrackLimitsStepsPerPenalty", ctypes.c_uint8),
        ("mTrackLimitsStepsPerPoint", ctypes.c_uint8),
        ("mExpansion", ctypes.c_ubyte * 187),
        ("mVehicle", ctypes.c_void_p),
    ]


class LMUApplicationStateV01(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("mAppWindow", ctypes.c_void_p),
        ("mWidth", ctypes.c_uint32),
        ("mHeight", ctypes.c_uint32),
        ("mRefreshRate", ctypes.c_uint32),
        ("mWindowed", ctypes.c_uint32),
        ("mOptionsLocation", ctypes.c_ubyte),
        ("mOptionsPage", ctypes.c_char * 31),
        ("mExpansion", ctypes.c_ubyte * 204),
    ]


# Outer SharedMemoryInterface.hpp structs use default 64-bit alignment (no _pack_ = 4)
class LMUSharedMemoryGeneric(ctypes.Structure):
    _fields_ = [
        ("events", ctypes.c_uint32 * 16),
        ("gameVersion", ctypes.c_int32),
        ("FFBTorque", ctypes.c_float),
        ("appInfo", LMUApplicationStateV01),
    ]


class LMUSharedMemoryPathData(ctypes.Structure):
    _fields_ = [
        ("userData", ctypes.c_char * 260),
        ("customVariables", ctypes.c_char * 260),
        ("stewardResults", ctypes.c_char * 260),
        ("playerProfile", ctypes.c_char * 260),
        ("pluginsFolder", ctypes.c_char * 260),
    ]


class LMUSharedMemoryScoringData(ctypes.Structure):
    _fields_ = [
        ("scoringInfo", LMUScoringInfoV01),
        ("scoringStreamSize", ctypes.c_size_t),
        ("vehScoringInfo", LMUVehicleScoringInfoV01 * 104),
        ("scoringStream", ctypes.c_char * 65536),
    ]


class LMUSharedMemoryTelemetryData(ctypes.Structure):
    _fields_ = [
        ("activeVehicles", ctypes.c_uint8),
        ("playerVehicleIdx", ctypes.c_uint8),
        ("playerHasVehicle", ctypes.c_bool),
        ("telemInfo", LMUTelemInfoV01 * 104),
    ]


class LMUSharedMemoryObjectOut(ctypes.Structure):
    _fields_ = [
        ("generic", LMUSharedMemoryGeneric),
        ("paths", LMUSharedMemoryPathData),
        ("scoring", LMUSharedMemoryScoringData),
        ("telemetry", LMUSharedMemoryTelemetryData),
    ]


class LMUSharedMemoryLayout(ctypes.Structure):
    _fields_ = [
        ("data", LMUSharedMemoryObjectOut),
    ]


# ==============================================================================
# PART 2: LEGACY rFactor 2 SHARED MEMORY PLUGIN ($rFactor2SMMP_Telemetry$)
# ==============================================================================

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


def _map_lmu_session(raw_sess: int) -> int:
    """Map rF2/LMU mSession to ACC session enum (0=Practice, 1=Qualify, 2=Race)."""
    if raw_sess in (0, 1, 2, 3, 4, 9):
        return 0  # TestDay / Practice 1-4 / Warmup
    if raw_sess in (5, 6, 7, 8):
        return 1  # Qualify 1-4
    if raw_sess >= 10:
        return 2  # Race 1-4
    return -1


def _map_lmu_sector(raw_sector: int) -> int:
    """Map rF2/LMU mSector (1=S1, 2=S2, 0=S3) to ACC sector index (0=S1, 1=S2, 2=S3)."""
    if raw_sector == 1:
        return 0
    if raw_sector == 2:
        return 1
    return 2


class LMUSharedMemoryReader:
    """Reads native LMU Shared Memory (LMU_Data) with automatic fallback to rF2 plugin."""

    def __init__(self) -> None:
        # Native LMU_Data handles
        self._native_handle: Optional[int] = None
        self._native_view: Optional[int] = None
        self._native_size = ctypes.sizeof(LMUSharedMemoryLayout)
        self._native_last_et: float = -1.0
        self._native_stale_ticks: int = 0

        # Legacy rF2 plugin handles
        self._handle: Optional[int] = None
        self._view: Optional[int] = None
        self._size = ctypes.sizeof(rF2Telemetry)
        self._scoring_handle: Optional[int] = None
        self._scoring_view: Optional[int] = None
        self._scoring_size = ctypes.sizeof(rF2Scoring)
        self._last_ver: int = -1
        self._stale_ticks: int = 0

        # Shared lap-tracking state
        self._tracked_lap: int = -1
        self._safe_completed_laps: int = 0
        self._prev_lap_dist_pct: Optional[float] = None
        self._lap_invalidated: bool = False
        self._last_penalties: int = 0
        self._last_track_limits_steps: int = -1
        self._off_track_ticks: int = 0
        self._packet_id: int = 0

    def _ensure_native_open(self) -> bool:
        if self._native_view:
            return True
        handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, "LMU_Data")
        if not handle:
            return False
        view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, self._native_size)
        if not view:
            kernel32.CloseHandle(handle)
            return False
        self._native_handle = handle
        self._native_view = view
        return True

    def _close_native(self) -> None:
        if self._native_view:
            kernel32.UnmapViewOfFile(self._native_view)
            self._native_view = None
        if self._native_handle:
            kernel32.CloseHandle(self._native_handle)
            self._native_handle = None

    def _ensure_legacy_open(self) -> bool:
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

    def _close_legacy(self) -> None:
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

    def close(self) -> None:
        self._close_native()
        self._close_legacy()

    def _build_snapshot(
        self,
        v,
        wheels,
        *,
        is_native: bool,
        air_temp: float,
        road_temp: float,
        lap_dist_total: float,
        player_lap_dist: float,
        in_pits: int,
        last_lap_ms: int,
        best_lap_ms: int,
        player_place: int,
        sector_idx: int,
        session_time_left: float,
        mapped_session: int,
        scoring_lap_invalid: bool,
        scoring_track_name: str,
        game_phase: int,
        in_realtime: bool,
        nearest_opponent_id: Optional[str] = None,
        nearest_opponent_distance_m: Optional[float] = None,
    ):
        from acc_reader import ACCSnapshot

        p = SPageFilePhysics()
        g = SPageFileGraphic()
        s = SPageFileStatic()

        self._packet_id += 1
        p.packetId = self._packet_id
        g.packetId = self._packet_id

        # Speed & velocities
        vx = float(v.mLocalVel.x)
        vy = float(v.mLocalVel.y)
        vz = float(v.mLocalVel.z)
        spd_ms = math.sqrt(vx * vx + vy * vy + vz * vz)
        p.speedKmh = float(spd_ms * 3.6)
        p.localVelocity[0] = vx
        p.localVelocity[1] = vy
        p.localVelocity[2] = -vz  # rF2 +z points backward
        p.velocity[0] = vx
        p.velocity[1] = vy
        p.velocity[2] = -vz

        # Angular velocity
        p.localAngularVel[0] = float(v.mLocalRot.x)
        p.localAngularVel[1] = float(v.mLocalRot.y)
        p.localAngularVel[2] = float(v.mLocalRot.z)

        # Driver inputs
        p.gas = float(max(0.0, min(1.0, v.mUnfilteredThrottle)))
        p.brake = float(max(0.0, min(1.0, v.mUnfilteredBrake)))
        p.clutch = float(max(0.0, min(1.0, v.mUnfilteredClutch)))
        p.steerAngle = float(max(-1.0, min(1.0, v.mUnfilteredSteering)))

        # Drivetrain & engine
        p.gear = int(v.mGear) + 1  # rF2/LMU: -1=R, 0=N, 1=1st -> ACC: 0=R, 1=N, 2=1st
        p.rpms = int(max(0.0, v.mEngineRPM))
        max_rpm = int(max(0.0, v.mEngineMaxRPM))
        p.currentMaxRpm = max_rpm
        p.fuel = float(max(0.0, v.mFuel))
        p.waterTemp = float(v.mEngineWaterTemp)
        p.airTemp = float(air_temp)
        p.roadTemp = float(road_temp)

        # G-Forces (m/s^2 -> G)
        p.accG[0] = float(v.mLocalAccel.x / 9.81)
        p.accG[1] = float(v.mLocalAccel.y / 9.81)
        p.accG[2] = float(-v.mLocalAccel.z / 9.81)

        # Aero, brakes, electronics
        p.rideHeight[0] = float(max(0.0, v.mFrontRideHeight))
        p.rideHeight[1] = float(max(0.0, v.mRearRideHeight))
        rear_bias = float(v.mRearBrakeBias)
        if 0.0 < rear_bias < 1.0:
            p.brakeBias = float(1.0 - rear_bias)
        if v.mTurboBoostPressure > 0.0:
            p.turboBoost = float(v.mTurboBoostPressure / 100000.0)
        p.pitLimiterOn = 1 if (int(v.mSpeedLimiter) > 0 or (is_native and bool(v.mSpeedLimiterActive))) else 0
        p.drsEnabled = 1 if int(v.mRearFlapActivated) > 0 else 0
        p.drsAvailable = 1 if int(v.mRearFlapLegalStatus) == 2 else 0

        if is_native:
            p.tcinAction = 1 if bool(v.mTCActive) else 0
            p.absInAction = 1 if bool(v.mABSActive) else 0
            p.tc = float(v.mTC)
            p.abs = float(v.mABS)
            p.kersCharge = float(max(0.0, min(1.0, v.mBatteryChargeFraction)))

        # Car damage (8 dent zones 0..2 -> ACC 5 zones 0..100 for incident_detector)
        dents = [int(v.mDentSeverity[k]) for k in range(8)]
        p.carDamage[0] = float(max(dents[0], dents[1]) * 50.0)  # Front
        p.carDamage[1] = float(max(dents[4], dents[5]) * 50.0)  # Rear
        p.carDamage[2] = float(max(dents[6], dents[7]) * 50.0)  # Left
        p.carDamage[3] = float(max(dents[2], dents[3]) * 50.0)  # Right
        p.carDamage[4] = float(sum(dents) * 12.5)               # Centre/total

        # 4 Wheels (FL, FR, RL, RR) + detecção nativa de off-track (mSurfaceType: 2=grass, 3=dirt, 4=gravel)
        wheels_off_track = 0
        for i in range(4):
            w = wheels[i]
            if int(w.mSurfaceType) in (2, 3, 4):
                wheels_off_track += 1
            p.wheelPressure[i] = float(w.mPressure * 0.145038) if w.mPressure > 10.0 else 0.0
            t0 = float(max(0.0, w.mTemperature[0] - 273.15)) if w.mTemperature[0] > 100.0 else 0.0
            t1 = float(max(0.0, w.mTemperature[1] - 273.15)) if w.mTemperature[1] > 100.0 else 0.0
            t2 = float(max(0.0, w.mTemperature[2] - 273.15)) if w.mTemperature[2] > 100.0 else 0.0
            p.tyreTempI[i] = t0
            p.tyreTempM[i] = t1
            p.tyreTempO[i] = t2
            p.tyreCoreTemperature[i] = (t0 + t1 + t2) / 3.0 if (t0 + t1 + t2) > 0.0 else 0.0
            p.tyreWear[i] = float(max(0.0, min(1.0, w.mWear)))
            p.brakeTemp[i] = float(max(0.0, w.mBrakeTemp))
            p.brakePressure[i] = float(max(0.0, w.mBrakePressure))
            p.suspensionTravel[i] = float(w.mSuspensionDeflection)
            p.wheelLoad[i] = float(max(0.0, w.mTireLoad))
            p.camberRAD[i] = float(w.mCamber)
            p.wheelAngularSpeed[i] = float(w.mRotation)
            p.wheelSlip[i] = float(max(0.0, min(1.0, 1.0 - w.mGripFract)))

        p.numberOfTyresOut = int(wheels_off_track)

        # Lap tracking & official LMU invalidation (combines ALL 5 native signals)
        cur_lap = int(v.mLapNumber)
        if cur_lap != self._tracked_lap:
            self._tracked_lap = cur_lap
            self._lap_invalidated = False
            self._off_track_ticks = 0
            if is_native:
                self._last_track_limits_steps = int(v.mTrackLimitsSteps)

        # 1. Native LMU mLapInvalidated & scoring mCountLapFlag / penalties
        if scoring_lap_invalid or (is_native and bool(v.mLapInvalidated)):
            self._lap_invalidated = True

        # 2. Native LMU mTrackLimitsSteps increment (track cut / off-track)
        if is_native:
            cur_tl = int(v.mTrackLimitsSteps)
            if self._last_track_limits_steps >= 0 and cur_tl > self._last_track_limits_steps:
                self._lap_invalidated = True
            self._last_track_limits_steps = cur_tl

        # 3. All 4 wheels off asphalt (grass/dirt/gravel) while moving outside pits
        if in_pits == 0 and p.speedKmh > 15.0 and wheels_off_track >= 4:
            self._off_track_ticks += 1
            if self._off_track_ticks >= 3:
                self._lap_invalidated = True
        else:
            self._off_track_ticks = 0

        # Graphics state
        if game_phase == 9:
            g.status = 3  # AC_PAUSE
        elif in_realtime or p.speedKmh > 1.0 or p.rpms > 200:
            g.status = 2  # AC_LIVE
        else:
            g.status = 0  # AC_OFF (in menu/garage monitor)

        g.session = mapped_session
        g.isInPit = int(in_pits)
        cur_lap_dist_pct = (
            float(max(0.0, min(1.0, player_lap_dist / lap_dist_total)))
            if lap_dist_total > 100.0
            else 0.0
        )
        cur_elapsed_ms = int(max(0.0, (v.mElapsedTime - v.mLapStartET) * 1000.0))
        real_sf_cross = (
            self._prev_lap_dist_pct is not None
            and self._prev_lap_dist_pct > 0.80
            and cur_lap_dist_pct < 0.20
        )
        raw_completed = max(0, cur_lap)
        if raw_completed < self._safe_completed_laps:
            # Session restart / reset
            self._safe_completed_laps = raw_completed
        elif raw_completed > self._safe_completed_laps:
            # Guard against bogus mTotalLaps/mLapNumber increments during Return to Garage / ESC / pit reset
            if (in_pits == 1 or not in_realtime) and not real_sf_cross:
                pass
            elif last_lap_ms < 15_000 and not real_sf_cross and cur_elapsed_ms < 15_000:
                pass
            else:
                self._safe_completed_laps = raw_completed
        self._prev_lap_dist_pct = cur_lap_dist_pct if lap_dist_total > 100.0 else self._prev_lap_dist_pct

        g.completedLaps = self._safe_completed_laps
        g.position = max(0, int(player_place))
        g.currentSectorIndex = sector_idx
        g.iCurrentTime = cur_elapsed_ms
        if last_lap_ms >= 15_000:
            g.iLastTime = last_lap_ms
        if best_lap_ms >= 15_000:
            g.iBestTime = best_lap_ms
        if session_time_left > 0.0:
            g.sessionTimeLeft = float(session_time_left)
        if lap_dist_total > 100.0:
            g.normalizedCarPosition = cur_lap_dist_pct
            s.trackSPlineLength = float(lap_dist_total)
        g.isValidLap = 0 if self._lap_invalidated else 1
        g.carCoordinates[0][0] = float(v.mPos.x)
        g.carCoordinates[0][1] = float(v.mPos.y)
        g.carCoordinates[0][2] = float(v.mPos.z)

        # Static metadata - ALWAYS truncate to 32 chars (SPageFileStatic uses c_wchar * 33!)
        track_name = scoring_track_name or _decode_cstr(bytes(v.mTrackName))
        car_model_native = _decode_cstr(bytes(v.mVehicleModel)) if is_native else ""
        car_name = car_model_native or _decode_cstr(bytes(v.mVehicleName))
        s.smVersion = "LMU"
        s.track = (track_name or "LMU Track")[:32]
        s.carModel = (car_name or "LMU Car")[:32]
        s.sectorCount = 3
        s.maxRpm = max_rpm
        s.maxFuel = float(max(0.0, v.mFuelCapacity))

        return ACCSnapshot(
            physics=p,
            graphics=g,
            static=s,
            nearest_opponent_id=nearest_opponent_id,
            nearest_opponent_distance_m=nearest_opponent_distance_m,
        )

    def _read_native(self):
        """Read from native LMU Shared Memory (LMU_Data)."""
        if not self._ensure_native_open():
            return None
        try:
            # Snapshot copy prevents mid-frame struct tearing while LMU physics thread writes LMU_Data
            native_buf = (ctypes.c_char * self._native_size).from_address(self._native_view)
            layout = LMUSharedMemoryLayout.from_buffer_copy(native_buf)
            data = layout.data
            telem_block = data.telemetry
            scoring_block = data.scoring

            active_veh = int(telem_block.activeVehicles)
            if active_veh <= 0 or active_veh > 104:
                return None

            # Select player vehicle
            v = None
            if bool(telem_block.playerHasVehicle):
                idx = int(telem_block.playerVehicleIdx)
                if 0 <= idx < active_veh:
                    v = telem_block.telemInfo[idx]

            # Read scoring info
            info = scoring_block.scoringInfo
            air_temp = float(info.mAmbientTemp) if -20.0 < info.mAmbientTemp < 80.0 else 0.0
            road_temp = float(info.mTrackTemp) if -20.0 < info.mTrackTemp < 95.0 else 0.0
            lap_dist_total = float(info.mLapDist) if info.mLapDist > 100.0 else 0.0
            mapped_session = _map_lmu_session(int(info.mSession))
            scoring_track_name = _decode_cstr(bytes(info.mTrackName))
            game_phase = int(info.mGamePhase)
            in_realtime = bool(info.mInRealtime)
            session_time_left = float(info.mSessionTimeRemaining) if info.mSessionTimeRemaining > 0.0 else 0.0

            player_id: Optional[int] = None
            in_pits = 0
            player_lap_dist = 0.0
            last_lap_ms = 0
            best_lap_ms = 0
            player_place = 0
            sector_idx = 0
            scoring_lap_invalid = False

            s_num = min(104, max(0, int(info.mNumVehicles)))
            for i in range(s_num):
                sv = scoring_block.vehScoringInfo[i]
                if bool(sv.mIsPlayer):
                    player_id = int(sv.mID)
                    in_pits = 1 if (bool(sv.mInPits) or bool(sv.mInGarageStall)) else 0
                    player_lap_dist = float(sv.mLapDist)
                    player_place = int(sv.mPlace)
                    sector_idx = _map_lmu_sector(int(sv.mSector))
                    if sv.mLastLapTime >= 15.0:
                        last_lap_ms = int(sv.mLastLapTime * 1000.0)
                    if sv.mBestLapTime >= 15.0:
                        best_lap_ms = int(sv.mBestLapTime * 1000.0)
                    if int(sv.mCountLapFlag) == 0 and int(sv.mTotalLaps) >= 0:
                        scoring_lap_invalid = True
                    pen = int(sv.mNumPenalties)
                    if pen > self._last_penalties:
                        scoring_lap_invalid = True
                    self._last_penalties = pen
                    break

            if v is None and player_id is not None:
                for i in range(active_veh):
                    if int(telem_block.telemInfo[i].mID) == player_id:
                        v = telem_block.telemInfo[i]
                        break

            if v is None:
                best_idx = 0
                best_score = -1.0
                for i in range(active_veh):
                    cand = telem_block.telemInfo[i]
                    spd = math.sqrt(cand.mLocalVel.x ** 2 + cand.mLocalVel.y ** 2 + cand.mLocalVel.z ** 2)
                    score = spd * 10.0 + float(cand.mEngineRPM) * 0.01
                    if score > best_score:
                        best_score = score
                        best_idx = i
                v = telem_block.telemInfo[best_idx]

            # Stale detection (detect if LMU exited and left shared memory behind)
            cur_et = float(v.mElapsedTime)
            if cur_et == self._native_last_et and not in_realtime:
                self._native_stale_ticks += 1
                if self._native_stale_ticks > 400:
                    self._native_stale_ticks = 0
                    self._native_last_et = -1.0
                    self._close_native()
                    return None
            else:
                self._native_last_et = cur_et
                self._native_stale_ticks = 0

            # Calcula oponente mais próximo em 3D (metros) a partir do scoring do LMU
            nearest_opp_id: Optional[str] = None
            nearest_opp_dist: Optional[float] = None
            try:
                px, py, pz = float(v.mPos.x), float(v.mPos.y), float(v.mPos.z)
                min_d = float("inf")
                for i in range(s_num):
                    sv = scoring_block.vehScoringInfo[i]
                    if bool(sv.mIsPlayer) or int(sv.mID) == int(v.mID):
                        continue
                    ox, oy, oz = float(sv.mPos.x), float(sv.mPos.y), float(sv.mPos.z)
                    if ox == 0.0 and oy == 0.0 and oz == 0.0:
                        continue
                    d = math.sqrt((px - ox) ** 2 + (py - oy) ** 2 + (pz - oz) ** 2)
                    if d < min_d:
                        min_d = d
                        nearest_opp_id = f"lmu_{int(sv.mID)}"
                if math.isfinite(min_d):
                    nearest_opp_dist = round(min_d, 2)
            except Exception:
                pass

            return self._build_snapshot(
                v,
                v.mWheel,
                is_native=True,
                air_temp=air_temp,
                road_temp=road_temp,
                lap_dist_total=lap_dist_total,
                player_lap_dist=player_lap_dist,
                in_pits=in_pits,
                last_lap_ms=last_lap_ms,
                best_lap_ms=best_lap_ms,
                player_place=player_place,
                sector_idx=sector_idx,
                session_time_left=session_time_left,
                mapped_session=mapped_session,
                scoring_lap_invalid=scoring_lap_invalid,
                scoring_track_name=scoring_track_name,
                game_phase=game_phase,
                in_realtime=in_realtime,
                nearest_opponent_id=nearest_opp_id,
                nearest_opponent_distance_m=nearest_opp_dist,
            )
        except Exception:
            self._close_native()
            return None

    def _read_legacy(self):
        """Fallback: Read from legacy rFactor 2 Shared Memory Plugin."""
        if not self._ensure_legacy_open():
            return None
        try:
            buf = (ctypes.c_char * self._size).from_address(self._view)
            telem = rF2Telemetry.from_buffer_copy(buf)
            ver = int(telem.mVersionUpdateEnd)
            if ver == self._last_ver:
                self._stale_ticks += 1
                if self._stale_ticks > 250:
                    self._stale_ticks = 0
                    # Atomic kernel-refcount probe: close and immediately reopen.
                    # If rF2/LMU is still running (paused/menu), reopen succeeds with ZERO flicker;
                    # if the game actually exited, reopen fails -> clean disconnect.
                    self._close_legacy()
                    if not self._ensure_legacy_open():
                        self._last_ver = -1
                        return None
            else:
                self._last_ver = ver
                self._stale_ticks = 0

            num_veh = int(telem.mNumVehicles)
            if num_veh <= 0 or num_veh > 128:
                return None

            player_id: Optional[int] = None
            in_pits = 0
            air_temp = 0.0
            road_temp = 0.0
            lap_dist_total = 0.0
            player_lap_dist = 0.0
            last_lap_ms = 0
            best_lap_ms = 0
            player_place = 0
            sector_idx = 0
            session_time_left = 0.0
            scoring_lap_invalid = False
            mapped_session = -1
            scoring_track_name = ""
            game_phase = 5
            in_realtime = True

            if self._scoring_view:
                try:
                    s_buf = (ctypes.c_char * self._scoring_size).from_address(self._scoring_view)
                    scoring = rF2Scoring.from_buffer_copy(s_buf)
                    info = scoring.mScoringInfo
                    scoring_track_name = _decode_cstr(bytes(info.mTrackName))
                    if -20.0 < info.mAmbientTemp < 80.0:
                        air_temp = float(info.mAmbientTemp)
                    if -20.0 < info.mTrackTemp < 95.0:
                        road_temp = float(info.mTrackTemp)
                    if info.mLapDist > 100.0:
                        lap_dist_total = float(info.mLapDist)
                    mapped_session = _map_lmu_session(int(info.mSession))
                    game_phase = int(info.mGamePhase)
                    in_realtime = bool(info.mInRealtime)
                    if info.mEndET > info.mCurrentET:
                        session_time_left = float(info.mEndET - info.mCurrentET)

                    s_num = min(128, max(0, int(info.mNumVehicles)))
                    for i in range(s_num):
                        sv = scoring.mVehicles[i]
                        if sv.mIsPlayer == 1:
                            player_id = int(sv.mID)
                            in_pits = 1 if (sv.mInPits or sv.mInGarageStall) else 0
                            player_lap_dist = float(sv.mLapDist)
                            player_place = int(sv.mPlace)
                            sector_idx = _map_lmu_sector(int(sv.mSector))
                            if sv.mLastLapTime >= 15.0:
                                last_lap_ms = int(sv.mLastLapTime * 1000.0)
                            if sv.mBestLapTime >= 15.0:
                                best_lap_ms = int(sv.mBestLapTime * 1000.0)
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

            return self._build_snapshot(
                v,
                v.mWheels,
                is_native=False,
                air_temp=air_temp,
                road_temp=road_temp,
                lap_dist_total=lap_dist_total,
                player_lap_dist=player_lap_dist,
                in_pits=in_pits,
                last_lap_ms=last_lap_ms,
                best_lap_ms=best_lap_ms,
                player_place=player_place,
                sector_idx=sector_idx,
                session_time_left=session_time_left,
                mapped_session=mapped_session,
                scoring_lap_invalid=scoring_lap_invalid,
                scoring_track_name=scoring_track_name,
                game_phase=game_phase,
                in_realtime=in_realtime,
            )
        except Exception:
            self._close_legacy()
            return None

    def read(self):
        """Read LMU telemetry: tries native LMU_Data first, then legacy rF2 plugin."""
        snap = self._read_native()
        if snap is not None:
            return snap
        return self._read_legacy()
