"""
BESTLAPS Universal Native DirectInput 8 Force Feedback Engine (v2)
Pure-Python Win32 ctypes COM (dinput8.dll) — zero external dependencies.
Supports ALL Direct Drive, Belt & Gear wheelbases on Windows identically to iRacing:
Simagic (Alpha/EVO/Mini/U/M10), Fanatec (CSL DD/ClubSport DD/DD1/DD2), Moza (R3-R21),
Logitech (G29/G920/G923/G Pro DD), Thrustmaster (T300/T500/T-GT/TS-PC/T818),
Simucube 2, Asetek, VRS, Cammus & any HID PID Force Feedback wheelbase.
"""

from __future__ import annotations

import ctypes
import math
import sys
import threading
import time
from ctypes import wintypes
from typing import Any, Dict, List, Optional, Tuple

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
    DIENUM_STOP = 0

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
    DIPH_DEVICE = 0
    DIPROPAUTOCENTER_OFF = 0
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
    "moza",
    "simucube",
    "asetek",
    "vrs",
    "cammus",
    "logitech",
    "g29",
    "g920",
    "g923",
    "thrustmaster",
    "t300",
    "t500",
    "t818",
    "ts-pc",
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
        score -= 20
    return score


class DirectInputFfbEngine:
    """
    Universal Win32 DirectInput 8 Constant-Force FFB Engine (120 Hz + 420ms safety watchdog).
    Creates its own hidden process HWND so DISCL_EXCLUSIVE | DISCL_BACKGROUND works reliably
    across all Direct Drive, Belt & Gear wheelbases.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hwnd: Optional[int] = None
        self._di8: Optional[ctypes.c_void_p] = None
        self._device: Optional[ctypes.c_void_p] = None
        self._effect: Optional[ctypes.c_void_p] = None
        self._device_name: str = ""
        self._devices_found: List[str] = []
        self._last_error: str = ""
        self._ready: bool = False
        self._last_cmd_time: float = 0.0
        self._target_torque: float = 0.0
        self._kerb_level: float = 0.0
        self._abs_level: float = 0.0
        self._impact_level: float = 0.0
        self._impact_sign: float = 1.0
        self._test_until: float = 0.0
        self._test_strength: float = 0.0
        self._test_invert: bool = False
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_scan_time: float = 0.0

        if sys.platform == "win32":
            self._thread = threading.Thread(target=self._run_loop, name="BestlapsFFB", daemon=True)
            self._thread.start()

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "available": self._ready,
                "deviceName": self._device_name or None,
                "devicesFound": list(self._devices_found),
                "lastError": self._last_error or None,
                "platform": sys.platform,
            }

    def set_torque(
        self,
        torque: float,
        kerb: float = 0.0,
        abs_pulse: float = 0.0,
        impact: float = 0.0,
        min_force: float = 0.0,
        invert: bool = False,
    ) -> None:
        t = max(-1.0, min(1.0, float(torque)))
        if abs(t) > 0.008 and min_force > 0.0:
            mf = max(0.0, min(0.25, float(min_force)))
            t = math.copysign(mf + abs(t) * (1.0 - mf), t)
        if invert:
            t = -t
        with self._lock:
            self._target_torque = t
            self._kerb_level = max(0.0, min(1.0, float(kerb)))
            self._abs_level = max(0.0, min(1.0, float(abs_pulse)))
            if impact > self._impact_level:
                self._impact_level = max(0.0, min(1.0, float(impact)))
                self._impact_sign = -1.0 if t < 0 else 1.0
            self._last_cmd_time = time.perf_counter()

    def trigger_test_pulse(self, strength: float = 0.65, invert: bool = False) -> bool:
        with self._lock:
            self._test_strength = max(0.20, min(0.85, float(strength) * 0.55))
            self._test_invert = bool(invert)
            self._test_until = time.perf_counter() + 0.72
            self._last_cmd_time = time.perf_counter()
            return self._ready

    def stop_torque(self) -> None:
        with self._lock:
            self._target_torque = 0.0
            self._kerb_level = 0.0
            self._abs_level = 0.0
            self._impact_level = 0.0
            self._test_until = 0.0

    def shutdown(self) -> None:
        self._stop_evt.set()
        self.stop_torque()

    # -------------------------------------------------------------------------
    # Internal Win32 DirectInput8 COM Setup & 120 Hz Output Loop
    # -------------------------------------------------------------------------
    def _ensure_own_hwnd(self) -> Optional[int]:
        if self._hwnd:
            return self._hwnd
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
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
            # Hidden message/static window owned by this process -> satisfies DISCL_EXCLUSIVE!
            hwnd = user32.CreateWindowExW(
                0, "STATIC", "BestlapsFfbHost", 0, 0, 0, 1, 1, None, None, hinst, None
            )
            if hwnd:
                self._hwnd = int(hwnd)
                return self._hwnd
        except Exception as exc:
            self._last_error = f"CreateWindowExW failed: {exc}"
        return None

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
            ENUM_CB = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.POINTER(DIDEVICEINSTANCEW), ctypes.c_void_p)

            def _enum_cb(lpddi, _pvref):
                inst = lpddi.contents
                g = GUID(
                    inst.guidInstance.Data1,
                    inst.guidInstance.Data2,
                    inst.guidInstance.Data3,
                    (ctypes.c_ubyte * 8)(*list(inst.guidInstance.Data4)),
                )
                name = inst.tszProductName.strip() or inst.tszInstanceName.strip() or "DirectInput Wheel"
                candidates.append((_score_wheel_name(name), g, name))
                return DIENUM_CONTINUE

            cb = ENUM_CB(_enum_cb)
            enum_devices = _vtable_call(
                self._di8, 4, ctypes.c_long, wintypes.DWORD, ENUM_CB, ctypes.c_void_p, wintypes.DWORD
            )
            enum_devices(self._di8, DI8DEVCLASS_GAMECTRL, cb, None, DIEDFL_ATTACHEDONLY | DIEDFL_FORCEFEEDBACK)

            with self._lock:
                self._devices_found = [c[2] for c in candidates]

            if not candidates:
                self._last_error = "No DirectInput Force Feedback wheelbase detected"
                self._release_com()
                return False

            # Pick highest-priority wheelbase (Simagic/Fanatec/Moza/Logitech/Thrustmaster/Simucube/etc.)
            candidates.sort(key=lambda item: item[0], reverse=True)
            _, chosen_guid, chosen_name = candidates[0]

            dev_ptr = ctypes.c_void_p()
            create_device = _vtable_call(
                self._di8, 3, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p
            )
            hr = create_device(self._di8, ctypes.byref(chosen_guid), ctypes.byref(dev_ptr), None)
            if hr != DI_OK or not dev_ptr.value:
                self._last_error = f"CreateDevice({chosen_name}) hr={hr:#x}"
                self._release_com()
                return False
            self._device = dev_ptr

            # Build minimal universal 1-axis (X steering) DIDATAFORMAT in memory (zero DLL symbol dependency!)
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

            # Disable built-in centering spring so true SAT physics controls the wheel
            prop = DIPROPDWORD()
            prop.diph.dwSize = ctypes.sizeof(DIPROPDWORD)
            prop.diph.dwHeaderSize = ctypes.sizeof(DIPROPHEADER)
            prop.diph.dwObj = 0
            prop.diph.dwHow = DIPH_DEVICE
            prop.dwData = DIPROPAUTOCENTER_OFF
            set_prop = _vtable_call(self._device, 6, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)
            set_prop(self._device, ctypes.c_void_p(DIPROP_AUTOCENTER), ctypes.byref(prop))

            # Acquire() -> vtable 7
            acquire = _vtable_call(self._device, 7, ctypes.c_long)
            hr_acq = acquire(self._device)
            if hr_acq not in (DI_OK, S_FALSE):
                self._last_error = f"Acquire hr={hr_acq:#x}"

            # CreateEffect(GUID_ConstantForce, &eff, &eff_ptr, NULL) -> vtable 18
            axes = (wintypes.DWORD * 1)(DIJOFS_X)
            dirs = (wintypes.LONG * 1)(0)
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

            eff_ptr = ctypes.c_void_p()
            create_eff = _vtable_call(
                self._device,
                18,
                ctypes.c_long,
                ctypes.POINTER(GUID),
                ctypes.POINTER(DIEFFECT),
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.c_void_p,
            )
            hr = create_eff(
                self._device, ctypes.byref(GUID_ConstantForce), ctypes.byref(eff), ctypes.byref(eff_ptr), None
            )
            if hr != DI_OK or not eff_ptr.value:
                self._last_error = f"CreateEffect(ConstantForce) hr={hr:#x}"
                self._release_com()
                return False
            self._effect = eff_ptr

            # IDirectInputEffect::Start(1, 0) -> vtable index 7
            start_eff = _vtable_call(self._effect, 7, ctypes.c_long, wintypes.DWORD, wintypes.DWORD)
            start_eff(self._effect, 1, 0)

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
            cf = DICONSTANTFORCE(mag)
            eff = DIEFFECT()
            eff.dwSize = ctypes.sizeof(DIEFFECT)
            eff.cbTypeSpecificParams = ctypes.sizeof(DICONSTANTFORCE)
            eff.lpvTypeSpecificParams = ctypes.cast(ctypes.byref(cf), ctypes.c_void_p)
            set_params = _vtable_call(self._effect, 6, ctypes.c_long, ctypes.POINTER(DIEFFECT), wintypes.DWORD)
            hr = set_params(self._effect, ctypes.byref(eff), DIEP_TYPESPECIFICPARAMS | DIEP_NORESTART)
            if hr in (DIERR_INPUTLOST, DIERR_NOTACQUIRED):
                acquire = _vtable_call(self._device, 7, ctypes.c_long)
                acquire(self._device)
                set_params(self._effect, ctypes.byref(eff), DIEP_TYPESPECIFICPARAMS | DIEP_START)
            return True
        except Exception:
            return False

    def _release_com(self) -> None:
        with self._lock:
            self._ready = False
            self._device_name = ""
        for ptr_name in ("_effect", "_device", "_di8"):
            ptr = getattr(self, ptr_name, None)
            if ptr:
                try:
                    release = _vtable_call(ptr, 2, wintypes.ULONG)
                    release(ptr)
                except Exception:
                    pass
                setattr(self, ptr_name, None)

    def _run_loop(self) -> None:
        self._init_directinput()
        self._last_scan_time = time.perf_counter()
        last_sent_mag = 999999

        while not self._stop_evt.is_set():
            now = time.perf_counter()
            if not self._ready:
                if now - self._last_scan_time > 3.5:
                    self._last_scan_time = now
                    self._init_directinput()
                time.sleep(0.25)
                continue

            with self._lock:
                if now < self._test_until:
                    rem = self._test_until - now
                    phase = 1.0 - (rem / 0.72)
                    wave = math.sin(phase * math.pi * 2.0)
                    torque = wave * self._test_strength * (-1.0 if self._test_invert else 1.0)
                elif now - self._last_cmd_time > 0.42:
                    torque = 0.0
                    self._kerb_level = 0.0
                    self._abs_level = 0.0
                    self._impact_level = 0.0
                else:
                    torque = self._target_torque
                    if self._kerb_level > 0.02:
                        torque += math.sin(now * 2.0 * math.pi * 28.0) * self._kerb_level * 0.18
                    if self._abs_level > 0.02:
                        torque += math.sin(now * 2.0 * math.pi * 16.0) * self._abs_level * 0.14
                    if self._impact_level > 0.02:
                        torque += self._impact_sign * self._impact_level * 0.55
                        self._impact_level = max(0.0, self._impact_level - 0.06)

            mag = max(-10000, min(10000, int(torque * 10000.0)))
            if abs(mag - last_sent_mag) >= 12 or (mag == 0 and last_sent_mag != 0):
                self._apply_magnitude(mag)
                last_sent_mag = mag

            time.sleep(0.008)  # 120 Hz FFB update loop

        self._apply_magnitude(0)
        self._release_com()
