"""
BESTLAPS Universal Native DirectInput 8 Force Feedback Engine (v3 — iRacing-Grade)
Pure-Python Win32 ctypes COM (dinput8.dll) — zero external dependencies.

Supports ALL Direct Drive, Belt & Gear wheelbases on Windows identically to iRacing:
- Simagic (Alpha / Alpha EVO 9/12/18Nm / Alpha Mini / Alpha U / M10 — full SimPro Manager 3 compatible)
- Fanatec (CSL DD / GT DD Pro / ClubSport DD / DD+ / Podium DD1 / DD2)
- Moza Racing (R3 / R5 / R9 / R12 / R16 / R21)
- Logitech (G29 / G920 / G923 / G Pro Racing DD)
- Thrustmaster (T150 / TMX / T248 / T300 / T500 / TX / T-GT II / TS-PC / T818 DD)
- Simucube 2 (Sport / Pro / Ultimate), Asetek, VRS DirectForce Pro, Cammus, PXN & any HID PID wheel.

Key DirectInput 8 HID PID details implemented:
1. Dedicated process-owned hidden HWND (CreateWindowExW) for DISCL_EXCLUSIVE | DISCL_BACKGROUND
2. Explicit DIPROP_AUTOCENTER = OFF & DIPROP_FFGAIN = 10000
3. Explicit SendForceFeedbackCommand(DISFFC_RESET) + SendForceFeedbackCommand(DISFFC_SETACTUATORSON)
4. Non-zero Cartesian direction vector rglDirection[0] = 1 (required by Windows pid.dll / SimPro / Fanatec / Moza!)
5. Dual hardware effects: GUID_ConstantForce (signed torque -10000..+10000 at 240 Hz) + GUID_Damper (hardware damping)
6. Automatic 420ms safety watchdog so wheel torque always zeros immediately on pause/close.
"""

from __future__ import annotations

from collections import deque
import ctypes
import math
import sys
import threading
import time
from ctypes import wintypes
from typing import Any, Deque, Dict, List, Optional, Tuple

if sys.platform == "win32":
    DIRECTINPUT_VERSION = 0x0800
    DI_OK = 0
    S_FALSE = 1
    DIERR_INPUTLOST = -2147024866
    DIERR_NOTACQUIRED = -2147024868

    DI8DEVCLASS_GAMECTRL = 4
    DIEDFL_ATTACHEDONLY = 0x00000001
    DIEDFL_FORCEFEEDBACK = 0x00000100
    DIENUM_CONTINUE = 1

    DISCL_EXCLUSIVE = 0x00000001
    DISCL_BACKGROUND = 0x00000008

    DIDF_ABSAXIS = 0x00000001
    DIDFT_AXIS = 0x00000003
    DIDFT_ANYINSTANCE = 0x00FFFF00
    DIDFT_OPTIONAL = 0x80000000

    DIEFF_CARTESIAN = 0x00000010
    DIEFF_OBJECTOFFSETS = 0x00000002
    DIEP_DURATION = 0x00000001
    DIEP_SAMPLEPERIOD = 0x00000002
    DIEP_GAIN = 0x00000004
    DIEP_TRIGGERBUTTON = 0x00000008
    DIEP_TRIGGERREPEATINTERVAL = 0x00000010
    DIEP_AXES = 0x00000020
    DIEP_DIRECTION = 0x00000040
    DIEP_TYPESPECIFICPARAMS = 0x00000100
    DIEP_START = 0x20000000
    DIEP_NORESTART = 0x80000000

    DIPROP_AUTOCENTER = 9
    DIPROP_FFGAIN = 10
    DIPH_DEVICE = 0
    DIPROPAUTOCENTER_OFF = 0

    DISFFC_RESET = 0x00000001
    DISFFC_STOPALL = 0x00000002
    DISFFC_SETACTUATORSON = 0x00000010

    INFINITE = 0xFFFFFFFF
    DIEB_NOTRIGGER = 0xFFFFFFFF
    DIJOFS_X = 0

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    def _make_guid(d1: int, d2: int, d3: int, d4: bytes) -> GUID:
        return GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))

    IID_IDirectInput8W = _make_guid(
        0xBF798031, 0x483A, 0x4DA2, bytes([0xAA, 0x99, 0x5D, 0x64, 0xED, 0x36, 0x97, 0x00])
    )
    GUID_XAxis = _make_guid(
        0xA36D02E0, 0xC9F3, 0x11CF, bytes([0xBF, 0xC7, 0x44, 0x45, 0x53, 0x54, 0x00, 0x00])
    )
    GUID_ConstantForce = _make_guid(
        0x13541C20, 0x8E33, 0x11D0, bytes([0x9A, 0xD0, 0x00, 0xA0, 0xC9, 0xA0, 0x6E, 0x35])
    )
    GUID_Damper = _make_guid(
        0x13541C28, 0x8E33, 0x11D0, bytes([0x9A, 0xD0, 0x00, 0xA0, 0xC9, 0xA0, 0x6E, 0x35])
    )
    GUID_Friction = _make_guid(
        0x13541C2A, 0x8E33, 0x11D0, bytes([0x9A, 0xD0, 0x00, 0xA0, 0xC9, 0xA0, 0x6E, 0x35])
    )
    GUID_Spring = _make_guid(
        0x13541C27, 0x8E33, 0x11D0, bytes([0x9A, 0xD0, 0x00, 0xA0, 0xC9, 0xA0, 0x6E, 0x35])
    )

    class DIDEVICEINSTANCEW(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("guidInstance", GUID),
            ("guidProduct", GUID),
            ("dwDevType", wintypes.DWORD),
            ("tszInstanceName", wintypes.WCHAR * 260),
            ("tszProductName", wintypes.WCHAR * 260),
            ("guidFFDriver", GUID),
            ("wUsagePage", wintypes.WORD),
            ("wUsage", wintypes.WORD),
        ]

    class DIOBJECTDATAFORMAT(ctypes.Structure):
        _fields_ = [
            ("pguid", ctypes.POINTER(GUID)),
            ("dwOfs", wintypes.DWORD),
            ("dwType", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
        ]

    class DIDATAFORMAT(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("dwObjSize", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("dwDataSize", wintypes.DWORD),
            ("dwNumObjs", wintypes.DWORD),
            ("rgodf", ctypes.POINTER(DIOBJECTDATAFORMAT)),
        ]

    class DIPROPHEADER(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("dwHeaderSize", wintypes.DWORD),
            ("dwObj", wintypes.DWORD),
            ("dwHow", wintypes.DWORD),
        ]

    class DIPROPDWORD(ctypes.Structure):
        _fields_ = [
            ("diph", DIPROPHEADER),
            ("dwData", wintypes.DWORD),
        ]

    class DICONSTANTFORCE(ctypes.Structure):
        _fields_ = [("lMagnitude", wintypes.LONG)]

    class DICONDITION(ctypes.Structure):
        _fields_ = [
            ("lOffset", wintypes.LONG),
            ("lPositiveCoefficient", wintypes.LONG),
            ("lNegativeCoefficient", wintypes.LONG),
            ("dwPositiveSaturation", wintypes.DWORD),
            ("dwNegativeSaturation", wintypes.DWORD),
            ("lDeadBand", wintypes.LONG),
        ]

    class DIDEVCAPS(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("dwDevType", wintypes.DWORD),
            ("dwAxes", wintypes.DWORD),
            ("dwButtons", wintypes.DWORD),
            ("dwPOVs", wintypes.DWORD),
            ("dwFFSamplePeriod", wintypes.DWORD),
            ("dwFFMinTimeResolution", wintypes.DWORD),
            ("dwFirmwareRevision", wintypes.DWORD),
            ("dwHardwareRevision", wintypes.DWORD),
            ("dwFFDriverVersion", wintypes.DWORD),
        ]

    class DIDEVICEOBJECTINSTANCEW(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("guidType", GUID),
            ("dwOfs", wintypes.DWORD),
            ("dwType", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("tszName", wintypes.WCHAR * 260),
            ("dwFFMaxForce", wintypes.DWORD),
            ("dwFFForceResolution", wintypes.DWORD),
            ("wCollectionNumber", wintypes.WORD),
            ("wDesignatorIndex", wintypes.WORD),
            ("wUsagePage", wintypes.WORD),
            ("wUsage", wintypes.WORD),
            ("dwDimension", wintypes.DWORD),
            ("wExponent", wintypes.WORD),
            ("wReportId", wintypes.WORD),
        ]

    class DIEFFECT(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("dwDuration", wintypes.DWORD),
            ("dwSamplePeriod", wintypes.DWORD),
            ("dwGain", wintypes.DWORD),
            ("dwTriggerButton", wintypes.DWORD),
            ("dwTriggerRepeatInterval", wintypes.DWORD),
            ("cAxes", wintypes.DWORD),
            ("rgdwAxes", ctypes.POINTER(wintypes.DWORD)),
            ("rglDirection", ctypes.POINTER(wintypes.LONG)),
            ("lpEnvelope", ctypes.c_void_p),
            ("cbTypeSpecificParams", wintypes.DWORD),
            ("lpvTypeSpecificParams", ctypes.c_void_p),
            ("dwStartDelay", wintypes.DWORD),
        ]

    def _vtable_call(obj_ptr: ctypes.c_void_p, idx: int, restype, *argtypes):
        vtable = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        func_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return func_type(vtable[idx])


WHEEL_PRIORITY_KEYWORDS = (
    "simagic",
    "alpha",
    "fanatec",
    "csl",
    "clubsport",
    "podium",
    "moza",
    "simucube",
    "asetek",
    "vrs",
    "cammus",
    "logitech",
    "g29",
    "g920",
    "g923",
    "g pro",
    "thrustmaster",
    "t150",
    "t248",
    "t300",
    "t500",
    "t818",
    "ts-pc",
    "t-gt",
    "pxn",
    "wheel",
    "racing",
    "direct drive",
    "base",
)


def _score_wheel_name(name: str) -> int:
    low = name.lower()
    score = 0
    for kw in WHEEL_PRIORITY_KEYWORDS:
        if kw in low:
            score += 10
    if "pedal" in low or "shifter" in low or "handbrake" in low:
        score -= 25
    return score


def _classify_di_role(name: str, has_ffb: bool) -> str:
    low = name.lower()
    if any(k in low for k in ("pedal", "p2000", "p1000", "p700", "p500", "heusinkveld", "simjack", "simsonn", "sr-p", "crp", "t-lcm", "tlcm", "v3 pedal", "csl pedal")):
        return "pedals"
    if any(k in low for k in ("shifter", "ds-8x", "q1s", "th8a", "h-pattern", "sequential", "cambio")):
        return "shifter"
    if any(k in low for k in ("handbrake", "tb-1", "tb-rs", "tss handbrake")):
        return "handbrake"
    if not has_ffb and any(k in low for k in ("zeus", "gt neo", "fx pro", "gt pro", "gts", "gtc", "cube controls", "gsi", "ascher", "turn racing", "rim", "formula wheel")):
        return "wheel_rim"
    if has_ffb or _score_wheel_name(name) > 0:
        return "wheelbase"
    return "gamepad"


def _detect_brand_label(name: str) -> str:
    low = name.lower()
    if "simagic" in low or "alpha" in low or "zeus" in low or "p700" in low or "p1000" in low or "p2000" in low:
        return "SIMAGIC"
    if "fanatec" in low or "csl" in low or "clubsport" in low or "podium" in low:
        return "FANATEC"
    if "moza" in low:
        return "MOZA RACING"
    if "logitech" in low or "g29" in low or "g920" in low or "g923" in low or "g pro" in low:
        return "LOGITECH"
    if "thrustmaster" in low or "t300" in low or "t500" in low or "t818" in low or "ts-pc" in low or "t-gt" in low or "t248" in low or "t-lcm" in low:
        return "THRUSTMASTER"
    if "simucube" in low:
        return "SIMUCUBE"
    if "asetek" in low:
        return "ASETEK"
    if "vrs" in low:
        return "VRS"
    if "cammus" in low:
        return "CAMMUS"
    if "heusinkveld" in low:
        return "HEUSINKVELD"
    if "simjack" in low or "simsonn" in low:
        return "SIMJACK"
    if "pxn" in low:
        return "PXN"
    return "USB"


class DirectInputFfbEngine:
    """
    Universal Win32 DirectInput 8 Constant-Force + Hardware Damper FFB Engine (240 Hz).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hwnd: Optional[int] = None
        self._di8: Optional[ctypes.c_void_p] = None
        self._device: Optional[ctypes.c_void_p] = None
        self._effect: Optional[ctypes.c_void_p] = None
        self._damper_effect: Optional[ctypes.c_void_p] = None
        self._friction_effect: Optional[ctypes.c_void_p] = None
        self._spring_effect: Optional[ctypes.c_void_p] = None
        self._device_name: str = ""
        self._devices_found: List[str] = []
        self._devices_detail: List[Dict[str, Any]] = []
        self._last_error: str = ""
        self._ready: bool = False
        self._last_cmd_time: float = 0.0
        self._target_torque: float = 0.0
        self._smooth_torque: float = 0.0
        self._sample_queue: Deque[float] = deque(maxlen=24)
        self._max_torque_cap: float = 1.0
        self._slew_rate: float = 0.0
        self._damping_level: float = 0.08
        self._friction_level: float = 0.02
        self._spring_level: float = 0.0
        self._kerb_level: float = 0.0
        self._kerb_freq_hz: float = 32.0
        self._abs_level: float = 0.0
        self._abs_freq_hz: float = 18.0
        self._impact_level: float = 0.0
        self._impact_sign: float = 1.0
        self._test_until: float = 0.0
        self._test_duration: float = 0.85
        self._test_pattern: str = "sweep"
        self._test_strength: float = 0.0
        self._test_invert: bool = False
        self._last_output_torque: float = 0.0
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_scan_time: float = 0.0

        if sys.platform == "win32":
            self._thread = threading.Thread(target=self._run_loop, name="BestlapsFFB", daemon=True)
            self._thread.start()

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            now = time.perf_counter()
            return {
                "available": self._ready,
                "deviceName": self._device_name or None,
                "devicesFound": list(self._devices_found),
                "devicesDetail": list(self._devices_detail),
                "hasHardwareDamper": self._damper_effect is not None,
                "hasHardwareFriction": self._friction_effect is not None,
                "hasHardwareSpring": self._spring_effect is not None,
                "activeTestPattern": self._test_pattern if now < self._test_until else None,
                "outputTorquePct": round(self._last_output_torque * 100.0, 1),
                "lastError": self._last_error or None,
                "platform": sys.platform,
            }

    def set_torque(
        self,
        torque: float,
        samples: Optional[List[float]] = None,
        kerb: float = 0.0,
        abs_pulse: float = 0.0,
        impact: float = 0.0,
        min_force: float = 0.0,
        damping: float = 0.08,
        friction: float = 0.02,
        spring: float = 0.0,
        max_torque_cap: float = 1.0,
        slew_rate: float = 0.0,
        kerb_freq_hz: float = 32.0,
        abs_freq_hz: float = 18.0,
        invert: bool = False,
    ) -> None:
        mf = max(0.0, min(0.25, float(min_force)))

        def _shape(val: float) -> float:
            v = max(-1.0, min(1.0, float(val)))
            if abs(v) > 0.008 and mf > 0.0:
                v = math.copysign(mf + abs(v) * (1.0 - mf), v)
            return -v if invert else v

        t = _shape(torque)
        shaped_batch: Optional[List[float]] = None
        if isinstance(samples, list) and len(samples) > 0:
            shaped_batch = [_shape(s) for s in samples[:18]]

        with self._lock:
            self._target_torque = t
            if shaped_batch is not None:
                # Replace stale leftover queue so latency stays < 3 ms while playing every 360 Hz sub-step!
                self._sample_queue.clear()
                self._sample_queue.extend(shaped_batch)
            self._max_torque_cap = max(0.15, min(1.0, float(max_torque_cap)))
            self._slew_rate = max(0.0, min(0.95, float(slew_rate)))
            self._damping_level = max(0.0, min(1.0, float(damping)))
            self._friction_level = max(0.0, min(1.0, float(friction)))
            self._spring_level = max(0.0, min(0.8, float(spring)))
            self._kerb_level = max(0.0, min(1.0, float(kerb)))
            self._kerb_freq_hz = max(14.0, min(60.0, float(kerb_freq_hz)))
            self._abs_level = max(0.0, min(1.0, float(abs_pulse)))
            self._abs_freq_hz = max(8.0, min(32.0, float(abs_freq_hz)))
            if impact > self._impact_level:
                self._impact_level = max(0.0, min(1.0, float(impact)))
                self._impact_sign = -1.0 if t < 0 else 1.0
            self._last_cmd_time = time.perf_counter()

    def trigger_test_pulse(
        self,
        strength: float = 0.65,
        invert: bool = False,
        pattern: str = "sweep",
        duration_sec: float = 0.90,
        kerb_freq_hz: float = 32.0,
        abs_freq_hz: float = 18.0,
        max_torque_cap: float = 1.0,
    ) -> bool:
        dur = max(0.30, min(2.50, float(duration_sec)))
        pat = str(pattern or "sweep").strip().lower()
        with self._lock:
            cap = max(0.15, min(1.0, float(max_torque_cap)))
            self._max_torque_cap = cap
            self._test_strength = max(0.15, min(cap, float(strength) * 0.55))
            self._test_invert = bool(invert)
            self._test_pattern = pat
            self._test_duration = dur
            self._kerb_freq_hz = max(14.0, min(60.0, float(kerb_freq_hz)))
            self._abs_freq_hz = max(8.0, min(32.0, float(abs_freq_hz)))
            self._test_until = time.perf_counter() + dur
            self._last_cmd_time = time.perf_counter()
            return self._ready

    def stop_torque(self) -> None:
        with self._lock:
            self._target_torque = 0.0
            self._smooth_torque = 0.0
            self._sample_queue.clear()
            self._kerb_level = 0.0
            self._abs_level = 0.0
            self._impact_level = 0.0
            self._spring_level = 0.0
            self._test_until = 0.0
            self._last_output_torque = 0.0

    def shutdown(self) -> None:
        self._stop_evt.set()
        self.stop_torque()

    # -------------------------------------------------------------------------
    # Internal Win32 DirectInput8 COM Setup & 240 Hz Output Loop
    # -------------------------------------------------------------------------
    def _ensure_own_hwnd(self) -> Optional[int]:
        if self._hwnd:
            return self._hwnd
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.CreateWindowExW.argtypes = [
                wintypes.DWORD,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                wintypes.DWORD,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.HWND,
                wintypes.HMENU,
                wintypes.HINSTANCE,
                wintypes.LPVOID,
            ]
            hinst = kernel32.GetModuleHandleW(None)
            # Top-level hidden WS_OVERLAPPEDWINDOW owned by this process -> required for DirectInput FFB!
            hwnd = user32.CreateWindowExW(
                0, "STATIC", "BestlapsFfbHost", 0x00CF0000, 0, 0, 100, 100, None, None, hinst, None
            )
            if hwnd:
                self._hwnd = int(hwnd)
                return self._hwnd
        except Exception as exc:
            self._last_error = f"CreateWindowExW failed: {exc}"
        return None

    def _set_device_dword_prop(self, prop_id: int, value: int) -> int:
        if not self._device:
            return -1
        prop = DIPROPDWORD()
        prop.diph.dwSize = ctypes.sizeof(DIPROPDWORD)
        prop.diph.dwHeaderSize = ctypes.sizeof(DIPROPHEADER)
        prop.diph.dwObj = 0
        prop.diph.dwHow = DIPH_DEVICE
        prop.dwData = int(value)
        set_prop = _vtable_call(self._device, 6, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)
        return int(set_prop(self._device, ctypes.c_void_p(prop_id), ctypes.byref(prop)))

    def _init_directinput(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            dinput8 = ctypes.windll.dinput8
            kernel32 = ctypes.windll.kernel32
            kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

            hwnd = self._ensure_own_hwnd()
            if not hwnd:
                return False

            hinst = kernel32.GetModuleHandleW(None)
            dinput8.DirectInput8Create.restype = ctypes.c_long
            dinput8.DirectInput8Create.argtypes = [
                wintypes.HINSTANCE,
                wintypes.DWORD,
                ctypes.POINTER(GUID),
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.c_void_p,
            ]
            di_ptr = ctypes.c_void_p()
            hr = dinput8.DirectInput8Create(
                hinst,
                DIRECTINPUT_VERSION,
                ctypes.byref(IID_IDirectInput8W),
                ctypes.byref(di_ptr),
                None,
            )
            if hr != DI_OK or not di_ptr.value:
                self._last_error = f"DirectInput8Create hr={hr:#x}"
                return False
            self._di8 = di_ptr

            candidates: List[Tuple[int, GUID, str]] = []
            # Enumerate ALL attached game controllers (wheelbases, USB rims, USB pedals, shifters, handbrakes!)
            all_attached: List[Tuple[GUID, str]] = []
            ffb_names = set()
            ENUM_CB = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.POINTER(DIDEVICEINSTANCEW), ctypes.c_void_p)

            def _enum_all_cb(lpddi, _pvref):
                inst = lpddi.contents
                g = GUID(
                    inst.guidInstance.Data1,
                    inst.guidInstance.Data2,
                    inst.guidInstance.Data3,
                    (ctypes.c_ubyte * 8)(*list(inst.guidInstance.Data4)),
                )
                name = inst.tszProductName.strip() or inst.tszInstanceName.strip() or "USB Controller"
                all_attached.append((g, name))
                return DIENUM_CONTINUE

            def _enum_ffb_cb(lpddi, _pvref):
                inst = lpddi.contents
                g = GUID(
                    inst.guidInstance.Data1,
                    inst.guidInstance.Data2,
                    inst.guidInstance.Data3,
                    (ctypes.c_ubyte * 8)(*list(inst.guidInstance.Data4)),
                )
                name = inst.tszProductName.strip() or inst.tszInstanceName.strip() or "DirectInput Wheel"
                ffb_names.add(name)
                candidates.append((_score_wheel_name(name), g, name))
                return DIENUM_CONTINUE

            enum_devices = _vtable_call(
                self._di8, 4, ctypes.c_long, wintypes.DWORD, ENUM_CB, ctypes.c_void_p, wintypes.DWORD
            )
            enum_devices(self._di8, DI8DEVCLASS_GAMECTRL, ENUM_CB(_enum_all_cb), None, DIEDFL_ATTACHEDONLY)
            enum_devices(
                self._di8, DI8DEVCLASS_GAMECTRL, ENUM_CB(_enum_ffb_cb), None, DIEDFL_ATTACHEDONLY | DIEDFL_FORCEFEEDBACK
            )

            # Inspect each attached device's axes & buttons (detects integrated CAN pedals/rims AND standalone USB pedals/rims!)
            create_device = _vtable_call(
                self._di8, 3, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p
            )
            detailed: List[Dict[str, Any]] = []
            for g, name in all_attached:
                has_ffb = name in ffb_names
                axis_names: List[str] = []
                axes_count = 0
                buttons_count = 0
                tmp_dev = ctypes.c_void_p()
                try:
                    if create_device(self._di8, ctypes.byref(g), ctypes.byref(tmp_dev), None) == DI_OK and tmp_dev.value:
                        caps = DIDEVCAPS()
                        caps.dwSize = ctypes.sizeof(DIDEVCAPS)
                        get_caps = _vtable_call(tmp_dev, 3, ctypes.c_long, ctypes.POINTER(DIDEVCAPS))
                        if get_caps(tmp_dev, ctypes.byref(caps)) == DI_OK:
                            axes_count = int(caps.dwAxes)
                            buttons_count = int(caps.dwButtons)
                        ENUM_OBJ = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.POINTER(DIDEVICEOBJECTINSTANCEW), ctypes.c_void_p)
                        def _obj_cb(lp, _p):
                            o = lp.contents
                            if o.dwType & 0x03:  # DIDFT_AXIS
                                lbl = o.tszName.strip()
                                if lbl:
                                    axis_names.append(lbl)
                            return DIENUM_CONTINUE
                        enum_obj = _vtable_call(tmp_dev, 4, ctypes.c_long, ENUM_OBJ, ctypes.c_void_p, wintypes.DWORD)
                        enum_obj(tmp_dev, ENUM_OBJ(_obj_cb), None, 0)
                        rel = _vtable_call(tmp_dev, 2, wintypes.ULONG)
                        rel(tmp_dev)
                except Exception:
                    pass
                low_axes = " ".join(axis_names).lower()
                has_integrated_pedals = any(k in low_axes for k in ("throttle", "brake", "gas", "clutch", "aceler"))
                has_integrated_rim = (
                    buttons_count >= 6
                    or "wheel right" in low_axes
                    or "wheel left" in low_axes
                    or "paddle" in low_axes
                )
                detailed.append(
                    {
                        "name": name,
                        "brand": _detect_brand_label(name),
                        "role": _classify_di_role(name, has_ffb),
                        "hasFfb": has_ffb,
                        "axesCount": axes_count,
                        "buttonsCount": buttons_count,
                        "axisNames": axis_names,
                        "hasIntegratedPedals": has_integrated_pedals,
                        "hasIntegratedRim": has_integrated_rim,
                    }
                )

            with self._lock:
                self._devices_found = [c[2] for c in candidates]
                self._devices_detail = detailed

            if not candidates:
                self._last_error = "No DirectInput Force Feedback wheelbase detected"
                self._release_com()
                return False

            candidates.sort(key=lambda item: item[0], reverse=True)
            _, chosen_guid, chosen_name = candidates[0]

            dev_ptr = ctypes.c_void_p()
            hr = create_device(self._di8, ctypes.byref(chosen_guid), ctypes.byref(dev_ptr), None)
            if hr != DI_OK or not dev_ptr.value:
                self._last_error = f"CreateDevice({chosen_name}) hr={hr:#x}"
                self._release_com()
                return False
            self._device = dev_ptr

            # Universal 1-axis X steering DIDATAFORMAT (works across ALL DirectInput wheel drivers!)
            x_guid = GUID_XAxis
            obj_fmt = (DIOBJECTDATAFORMAT * 1)()
            obj_fmt[0].pguid = ctypes.pointer(x_guid)
            obj_fmt[0].dwOfs = DIJOFS_X
            obj_fmt[0].dwType = DIDFT_AXIS | DIDFT_ANYINSTANCE | DIDFT_OPTIONAL
            obj_fmt[0].dwFlags = 0

            data_fmt = DIDATAFORMAT()
            data_fmt.dwSize = ctypes.sizeof(DIDATAFORMAT)
            data_fmt.dwObjSize = ctypes.sizeof(DIOBJECTDATAFORMAT)
            data_fmt.dwFlags = DIDF_ABSAXIS
            data_fmt.dwDataSize = 16
            data_fmt.dwNumObjs = 1
            data_fmt.rgodf = obj_fmt

            set_df = _vtable_call(self._device, 11, ctypes.c_long, ctypes.POINTER(DIDATAFORMAT))
            hr = set_df(self._device, ctypes.byref(data_fmt))
            if hr != DI_OK:
                self._last_error = f"SetDataFormat hr={hr:#x}"
                self._release_com()
                return False

            # SetCooperativeLevel(own_hwnd, DISCL_EXCLUSIVE | DISCL_BACKGROUND) -> vtable 13
            set_coop = _vtable_call(self._device, 13, ctypes.c_long, wintypes.HWND, wintypes.DWORD)
            hr = set_coop(self._device, wintypes.HWND(hwnd), DISCL_EXCLUSIVE | DISCL_BACKGROUND)
            if hr != DI_OK:
                self._last_error = f"SetCooperativeLevel hr={hr:#x}"
                self._release_com()
                return False

            # Disable artificial centering spring & set full 100% FF gain (SimPro/Fanatec/Moza/Logitech scale on top!)
            self._set_device_dword_prop(DIPROP_AUTOCENTER, DIPROPAUTOCENTER_OFF)
            self._set_device_dword_prop(DIPROP_FFGAIN, 10000)

            # Acquire() -> vtable 7
            acquire = _vtable_call(self._device, 7, ctypes.c_long)
            acquire(self._device)

            # SendForceFeedbackCommand (vtable 22): RESET then SETACTUATORSON (essential for HID PID DD bases!)
            send_ff = _vtable_call(self._device, 22, ctypes.c_long, wintypes.DWORD)
            send_ff(self._device, DISFFC_RESET)
            send_ff(self._device, DISFFC_SETACTUATORSON)

            # 1) Create Primary Constant Force Effect (with rglDirection[0] = 1 -> NON-ZERO Cartesian vector!)
            axes = (wintypes.DWORD * 1)(DIJOFS_X)
            dirs = (wintypes.LONG * 1)(1)
            cf = DICONSTANTFORCE(0)
            eff = DIEFFECT()
            eff.dwSize = ctypes.sizeof(DIEFFECT)
            eff.dwFlags = DIEFF_CARTESIAN | DIEFF_OBJECTOFFSETS
            eff.dwDuration = INFINITE
            eff.dwSamplePeriod = 0
            eff.dwGain = 10000
            eff.dwTriggerButton = DIEB_NOTRIGGER
            eff.dwTriggerRepeatInterval = 0
            eff.cAxes = 1
            eff.rgdwAxes = axes
            eff.rglDirection = dirs
            eff.lpEnvelope = None
            eff.cbTypeSpecificParams = ctypes.sizeof(DICONSTANTFORCE)
            eff.lpvTypeSpecificParams = ctypes.cast(ctypes.byref(cf), ctypes.c_void_p)
            eff.dwStartDelay = 0

            create_eff = _vtable_call(
                self._device,
                18,
                ctypes.c_long,
                ctypes.POINTER(GUID),
                ctypes.POINTER(DIEFFECT),
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.c_void_p,
            )
            eff_ptr = ctypes.c_void_p()
            hr = create_eff(
                self._device, ctypes.byref(GUID_ConstantForce), ctypes.byref(eff), ctypes.byref(eff_ptr), None
            )
            if hr != DI_OK or not eff_ptr.value:
                self._last_error = f"CreateEffect(ConstantForce) hr={hr:#x}"
                self._release_com()
                return False
            self._effect = eff_ptr

            # IDirectInputEffect::Start(1, 0) -> vtable 7
            start_eff = _vtable_call(self._effect, 7, ctypes.c_long, wintypes.DWORD, wintypes.DWORD)
            start_eff(self._effect, 1, 0)

            # 2) Create Optional Hardware Condition Effects (GUID_Damper, GUID_Friction, GUID_Spring)
            def _create_condition_effect(guid_ref: GUID, init_coeff: int) -> Optional[ctypes.c_void_p]:
                try:
                    cond = DICONDITION(0, init_coeff, init_coeff, 10000, 10000, 0)
                    c_eff = DIEFFECT()
                    c_eff.dwSize = ctypes.sizeof(DIEFFECT)
                    c_eff.dwFlags = DIEFF_CARTESIAN | DIEFF_OBJECTOFFSETS
                    c_eff.dwDuration = INFINITE
                    c_eff.dwSamplePeriod = 0
                    c_eff.dwGain = 10000
                    c_eff.dwTriggerButton = DIEB_NOTRIGGER
                    c_eff.dwTriggerRepeatInterval = 0
                    c_eff.cAxes = 1
                    c_eff.rgdwAxes = axes
                    c_eff.rglDirection = dirs
                    c_eff.lpEnvelope = None
                    c_eff.cbTypeSpecificParams = ctypes.sizeof(DICONDITION)
                    c_eff.lpvTypeSpecificParams = ctypes.cast(ctypes.byref(cond), ctypes.c_void_p)
                    c_eff.dwStartDelay = 0
                    ptr = ctypes.c_void_p()
                    hr_c = create_eff(self._device, ctypes.byref(guid_ref), ctypes.byref(c_eff), ctypes.byref(ptr), None)
                    if hr_c == DI_OK and ptr.value:
                        _vtable_call(ptr, 7, ctypes.c_long, wintypes.DWORD, wintypes.DWORD)(ptr, 1, 0)
                        return ptr
                except Exception:
                    pass
                return None

            self._damper_effect = _create_condition_effect(GUID_Damper, 1000)
            self._friction_effect = _create_condition_effect(GUID_Friction, 350)
            self._spring_effect = _create_condition_effect(GUID_Spring, 0)

            with self._lock:
                self._device_name = chosen_name
                self._last_error = ""
                self._ready = True
            return True
        except Exception as exc:
            self._last_error = f"Exception: {exc}"
            self._release_com()
            return False

    def _apply_magnitude(self, mag_int: int) -> bool:
        if not self._effect or not self._device:
            return False
        try:
            mag = max(-10000, min(10000, int(mag_int)))
            axes = (wintypes.DWORD * 1)(DIJOFS_X)
            dirs = (wintypes.LONG * 1)(1)
            cf = DICONSTANTFORCE(mag)
            eff = DIEFFECT()
            eff.dwSize = ctypes.sizeof(DIEFFECT)
            eff.dwFlags = DIEFF_CARTESIAN | DIEFF_OBJECTOFFSETS
            eff.dwDuration = INFINITE
            eff.dwSamplePeriod = 0
            eff.dwGain = 10000
            eff.dwTriggerButton = DIEB_NOTRIGGER
            eff.dwTriggerRepeatInterval = 0
            eff.cAxes = 1
            eff.rgdwAxes = axes
            eff.rglDirection = dirs
            eff.lpEnvelope = None
            eff.cbTypeSpecificParams = ctypes.sizeof(DICONSTANTFORCE)
            eff.lpvTypeSpecificParams = ctypes.cast(ctypes.byref(cf), ctypes.c_void_p)
            eff.dwStartDelay = 0
            set_params = _vtable_call(self._effect, 6, ctypes.c_long, ctypes.POINTER(DIEFFECT), wintypes.DWORD)
            # CRITICAL: Must use DIEP_TYPESPECIFICPARAMS | DIEP_START (verified live on Simagic Alpha EVO:
            # DIEP_NORESTART returns hr=0x3 DI_DOWNLOADSKIPPED and zero motor torque; DIEP_START returns hr=0x0!)
            hr = set_params(
                self._effect,
                ctypes.byref(eff),
                DIEP_TYPESPECIFICPARAMS | DIEP_START,
            )
            if hr in (DIERR_INPUTLOST, DIERR_NOTACQUIRED) or hr < 0:
                acquire = _vtable_call(self._device, 7, ctypes.c_long)
                hr_acq = acquire(self._device)
                if hr_acq < 0:
                    # Wheelbase was powered off or unplugged -> release so loop re-detects cleanly when back online
                    self._release_com()
                    return False
                send_ff = _vtable_call(self._device, 22, ctypes.c_long, wintypes.DWORD)
                send_ff(self._device, DISFFC_SETACTUATORSON)
                set_params(self._effect, ctypes.byref(eff), DIEP_TYPESPECIFICPARAMS | DIEP_START)
            return True
        except Exception:
            return False

    def _apply_condition(self, eff_ptr: Optional[ctypes.c_void_p], level01: float, scale: float = 5500.0) -> None:
        if not eff_ptr:
            return
        try:
            coeff = max(0, min(10000, int(level01 * scale)))
            axes = (wintypes.DWORD * 1)(DIJOFS_X)
            dirs = (wintypes.LONG * 1)(1)
            cond = DICONDITION(0, coeff, coeff, 10000, 10000, 0)
            eff = DIEFFECT()
            eff.dwSize = ctypes.sizeof(DIEFFECT)
            eff.dwFlags = DIEFF_CARTESIAN | DIEFF_OBJECTOFFSETS
            eff.dwDuration = INFINITE
            eff.dwSamplePeriod = 0
            eff.dwGain = 10000
            eff.dwTriggerButton = DIEB_NOTRIGGER
            eff.dwTriggerRepeatInterval = 0
            eff.cAxes = 1
            eff.rgdwAxes = axes
            eff.rglDirection = dirs
            eff.lpEnvelope = None
            eff.cbTypeSpecificParams = ctypes.sizeof(DICONDITION)
            eff.lpvTypeSpecificParams = ctypes.cast(ctypes.byref(cond), ctypes.c_void_p)
            eff.dwStartDelay = 0
            set_params = _vtable_call(eff_ptr, 6, ctypes.c_long, ctypes.POINTER(DIEFFECT), wintypes.DWORD)
            set_params(eff_ptr, ctypes.byref(eff), DIEP_TYPESPECIFICPARAMS | DIEP_START)
        except Exception:
            pass

    def _release_com(self) -> None:
        with self._lock:
            self._ready = False
            self._device_name = ""
        for ptr_name in ("_spring_effect", "_friction_effect", "_damper_effect", "_effect", "_device", "_di8"):
            ptr = getattr(self, ptr_name, None)
            if ptr:
                try:
                    release = _vtable_call(ptr, 2, wintypes.ULONG)
                    release(ptr)
                except Exception:
                    pass
                setattr(self, ptr_name, None)

    def _run_loop(self) -> None:
        # Initialize COM on this dedicated FFB thread (required by dinput8.dll / pid.dll HID FFB!)
        co_inited = False
        try:
            ole32 = ctypes.windll.ole32
            hr_co = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
            co_inited = hr_co in (0, 1)
        except Exception:
            pass

        self._init_directinput()
        self._last_scan_time = time.perf_counter()
        last_sent_mag = 999999
        last_sent_damp = -1.0
        last_sent_fric = -1.0
        last_sent_spring = -1.0
        last_nonzero_ts = 0.0
        hi_res_timer = False
        next_tick = time.perf_counter()
        TICK_360_SEC = 1.0 / 360.0

        while not self._stop_evt.is_set():
            now = time.perf_counter()
            if not self._ready:
                if hi_res_timer:
                    try:
                        ctypes.windll.winmm.timeEndPeriod(1)
                    except Exception:
                        pass
                    hi_res_timer = False
                if now - self._last_scan_time > 3.0:
                    self._last_scan_time = now
                    self._init_directinput()
                time.sleep(0.25)
                next_tick = time.perf_counter()
                continue

            is_active_ffb = False
            with self._lock:
                damp = self._damping_level
                fric = self._friction_level
                spr = self._spring_level
                cap = self._max_torque_cap
                if now < self._test_until:
                    is_active_ffb = True
                    rem = self._test_until - now
                    dur = max(0.1, self._test_duration)
                    phase = max(0.0, min(1.0, 1.0 - (rem / dur)))
                    env = math.sin(phase * math.pi)  # smooth fade-in & fade-out envelope
                    sign = -1.0 if self._test_invert else 1.0
                    pat = self._test_pattern
                    if pat == "left":
                        torque = env * self._test_strength * sign
                    elif pat == "right":
                        torque = -env * self._test_strength * sign
                    elif pat == "kerb":
                        torque = math.sin(now * 2.0 * math.pi * self._kerb_freq_hz) * self._test_strength * 0.65 * env
                    elif pat == "abs":
                        torque = math.sin(now * 2.0 * math.pi * self._abs_freq_hz) * self._test_strength * 0.55 * env
                    elif pat == "impact":
                        decay = math.exp(-phase * 5.2)
                        torque = math.cos(phase * math.pi * 3.0) * decay * self._test_strength * 1.15 * sign
                    elif pat == "center_spring":
                        torque = 0.0
                        spr = min(0.75, max(0.35, self._test_strength))
                    else:
                        # Default "sweep": smooth 1-cycle left -> right -> center
                        torque = math.sin(phase * math.pi * 2.0) * self._test_strength * sign
                elif now - self._last_cmd_time > 0.42:
                    torque = 0.0
                    self._smooth_torque = 0.0
                    self._sample_queue.clear()
                    damp = 0.0
                    fric = 0.0
                    spr = 0.0
                    self._kerb_level = 0.0
                    self._abs_level = 0.0
                    self._impact_level = 0.0
                else:
                    is_active_ffb = True
                    # Consume exact 360 Hz sub-step micro-batch sample (iRacing 360 Hz DD precision!)
                    raw_target = self._sample_queue.popleft() if self._sample_queue else self._target_torque
                    if self._slew_rate <= 0.01:
                        # Pure raw Linear Direct Drive: zero artificial filter lag!
                        self._smooth_torque = raw_target
                    else:
                        alpha = 1.0 - (self._slew_rate * 0.88)
                        self._smooth_torque += (raw_target - self._smooth_torque) * max(0.08, min(1.0, alpha))
                    torque = self._smooth_torque
                    if self._kerb_level > 0.02:
                        torque += math.sin(now * 2.0 * math.pi * self._kerb_freq_hz) * self._kerb_level * 0.20
                    if self._abs_level > 0.02:
                        torque += math.sin(now * 2.0 * math.pi * self._abs_freq_hz) * self._abs_level * 0.16
                    if self._impact_level > 0.02:
                        torque += self._impact_sign * self._impact_level * 0.65
                        self._impact_level = max(0.0, self._impact_level - 0.028)

                # Hard safety torque ceiling (protects wrists on 12-25Nm DD bases)
                torque = max(-cap, min(cap, torque))
                self._last_output_torque = torque

            if is_active_ffb and not hi_res_timer:
                try:
                    ctypes.windll.winmm.timeBeginPeriod(1)
                    hi_res_timer = True
                except Exception:
                    pass
            elif not is_active_ffb and hi_res_timer:
                try:
                    ctypes.windll.winmm.timeEndPeriod(1)
                except Exception:
                    pass
                hi_res_timer = False

            mag = max(-10000, min(10000, int(torque * 10000.0)))
            if mag != 0 and (now - last_nonzero_ts > 1.5):
                # Re-arm HID PID actuators after any idle gap or SimPro Manager 3 preset reload
                if self._device:
                    try:
                        _vtable_call(self._device, 7, ctypes.c_long)(self._device)
                        _vtable_call(self._device, 22, ctypes.c_long, wintypes.DWORD)(
                            self._device, DISFFC_SETACTUATORSON
                        )
                    except Exception:
                        pass
            if mag != 0:
                last_nonzero_ts = now
            # Ultra-fine 0.02% torque step resolution (0.0024 Nm on 12Nm Alpha EVO!)
            if abs(mag - last_sent_mag) >= 2 or (mag == 0 and last_sent_mag != 0):
                self._apply_magnitude(mag)
                last_sent_mag = mag

            if abs(damp - last_sent_damp) >= 0.03:
                self._apply_condition(self._damper_effect, damp, 5500.0)
                last_sent_damp = damp
            if abs(fric - last_sent_fric) >= 0.03:
                self._apply_condition(self._friction_effect, fric, 4500.0)
                last_sent_fric = fric
            if abs(spr - last_sent_spring) >= 0.03:
                self._apply_condition(self._spring_effect, spr, 6000.0)
                last_sent_spring = spr

            if is_active_ffb:
                # True 360 Hz precision frame-pacing (2.78 ms period)
                next_tick += TICK_360_SEC
                sleep_s = next_tick - time.perf_counter()
                if sleep_s > 0.0005:
                    time.sleep(sleep_s)
                elif sleep_s < -0.02:
                    next_tick = time.perf_counter()
            else:
                time.sleep(0.015)
                next_tick = time.perf_counter()

        if hi_res_timer:
            try:
                ctypes.windll.winmm.timeEndPeriod(1)
            except Exception:
                pass
        self._apply_magnitude(0)
        self._apply_condition(self._damper_effect, 0.0, 5500.0)
        self._apply_condition(self._friction_effect, 0.0, 4500.0)
        self._apply_condition(self._spring_effect, 0.0, 6000.0)
        self._release_com()
        if co_inited:
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:
                pass
