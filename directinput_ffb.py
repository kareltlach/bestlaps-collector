"""
BESTLAPS Native DirectInput Force Feedback Engine (Windows dinput8.dll via ctypes COM)
Zero external dependencies — drives real Constant Force torque (-10000..+10000) on ALL
Direct Drive, Belt & Gear steering wheels (Simagic Alpha/EVO/Mini/U, Fanatec, Moza,
Logitech G29/G920/G923/Pro, Thrustmaster, Simucube, Asetek, VRS, Cammus) just like iRacing.
"""

from __future__ import annotations

import ctypes
import math
import sys
import threading
import time
from ctypes import wintypes
from typing import Optional, Dict, Any

if sys.platform == "win32":
    # -------------------------------------------------------------------------
    # DirectInput 8 Constants & GUIDs
    # -------------------------------------------------------------------------
    DIRECTINPUT_VERSION = 0x0800
    DI_OK = 0
    DIERR_INPUTLOST = -2147024866
    DIERR_NOTACQUIRED = -2147024868

    DI8DEVCLASS_GAMECTRL = 4
    DIEDFL_ATTACHEDONLY = 0x00000001
    DIEDFL_FORCEFEEDBACK = 0x00000100
    DIENUM_CONTINUE = 1
    DIENUM_STOP = 0

    DISCL_EXCLUSIVE = 0x00000001
    DISCL_BACKGROUND = 0x00000008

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
    DIJOFS_X = 0  # Offset of lX axis in DIJOYSTATE2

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


class DirectInputFfbEngine:
    """
    Thread-safe DirectInput Constant-Force FFB driver with automatic safety watchdog.
    Runs a dedicated 120 Hz safety/effect loop so torque immediately returns to 0
    if the browser closes, pauses, or stops sending frames for > 400ms.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._di8: Optional[ctypes.c_void_p] = None
        self._device: Optional[ctypes.c_void_p] = None
        self._effect: Optional[ctypes.c_void_p] = None
        self._device_name: str = ""
        self._ready: bool = False
        self._last_cmd_time: float = 0.0
        self._target_torque: float = 0.0  # signed [-1.0 .. +1.0]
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

    def trigger_test_pulse(self, strength: float = 0.55, invert: bool = False) -> bool:
        with self._lock:
            self._test_strength = max(0.15, min(0.85, float(strength) * 0.55))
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
    def _init_directinput(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            dinput8 = ctypes.windll.dinput8
            kernel32 = ctypes.windll.kernel32
            user32 = ctypes.windll.user32

            hinst = kernel32.GetModuleHandleW(None)
            di_ptr = ctypes.c_void_p()
            hr = dinput8.DirectInput8Create(
                hinst,
                DIRECTINPUT_VERSION,
                ctypes.byref(IID_IDirectInput8W),
                ctypes.byref(di_ptr),
                None,
            )
            if hr != DI_OK or not di_ptr.value:
                return False
            self._di8 = di_ptr

            found_guid: Optional[GUID] = None
            found_name: str = ""

            ENUM_CB = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.POINTER(DIDEVICEINSTANCEW), ctypes.c_void_p)

            def _enum_cb(lpddi, _pvref):
                nonlocal found_guid, found_name
                inst = lpddi.contents
                found_guid = GUID(
                    inst.guidInstance.Data1,
                    inst.guidInstance.Data2,
                    inst.guidInstance.Data3,
                    (ctypes.c_ubyte * 8)(*list(inst.guidInstance.Data4)),
                )
                found_name = inst.tszProductName.strip() or inst.tszInstanceName.strip() or "DirectInput Wheel"
                return DIENUM_STOP

            cb = ENUM_CB(_enum_cb)
            # IDirectInput8W::EnumDevices is vtable index 4
            enum_devices = _vtable_call(
                self._di8, 4, ctypes.c_long, wintypes.DWORD, ENUM_CB, ctypes.c_void_p, wintypes.DWORD
            )
            enum_devices(self._di8, DI8DEVCLASS_GAMECTRL, cb, None, DIEDFL_ATTACHEDONLY | DIEDFL_FORCEFEEDBACK)

            if found_guid is None:
                self._release_com()
                return False

            # IDirectInput8W::CreateDevice is vtable index 3
            dev_ptr = ctypes.c_void_p()
            create_device = _vtable_call(
                self._di8, 3, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p
            )
            hr = create_device(self._di8, ctypes.byref(found_guid), ctypes.byref(dev_ptr), None)
            if hr != DI_OK or not dev_ptr.value:
                self._release_com()
                return False
            self._device = dev_ptr

            # SetDataFormat(&c_dfDIJoystick2) -> vtable index 11
            c_dfDIJoystick2 = ctypes.c_void_p.in_dll(dinput8, "c_dfDIJoystick2")
            set_df = _vtable_call(self._device, 11, ctypes.c_long, ctypes.c_void_p)
            set_df(self._device, ctypes.byref(c_dfDIJoystick2))

            # SetCooperativeLevel(hwnd, EXCLUSIVE | BACKGROUND) -> vtable index 13
            hwnd = user32.GetDesktopWindow()
            set_coop = _vtable_call(self._device, 13, ctypes.c_long, wintypes.HWND, wintypes.DWORD)
            hr = set_coop(self._device, hwnd, DISCL_EXCLUSIVE | DISCL_BACKGROUND)
            if hr != DI_OK:
                self._release_com()
                return False

            # Disable built-in centering spring (DIPROP_AUTOCENTER = OFF) -> SetProperty vtable index 6
            prop = DIPROPDWORD()
            prop.diph.dwSize = ctypes.sizeof(DIPROPDWORD)
            prop.diph.dwHeaderSize = ctypes.sizeof(DIPROPHEADER)
            prop.diph.dwObj = 0
            prop.diph.dwHow = DIPH_DEVICE
            prop.dwData = DIPROPAUTOCENTER_OFF
            set_prop = _vtable_call(self._device, 6, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)
            set_prop(self._device, ctypes.c_void_p(DIPROP_AUTOCENTER), ctypes.byref(prop))

            # Acquire() -> vtable index 7
            acquire = _vtable_call(self._device, 7, ctypes.c_long)
            acquire(self._device)

            # CreateEffect(GUID_ConstantForce, &eff, &eff_ptr, NULL) -> vtable index 18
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
                self._release_com()
                return False
            self._effect = eff_ptr

            # IDirectInputEffect::Start(1, 0) -> vtable index 9
            start_eff = _vtable_call(self._effect, 9, ctypes.c_long, wintypes.DWORD, wintypes.DWORD)
            start_eff(self._effect, 1, 0)

            with self._lock:
                self._device_name = found_name
                self._ready = True
            return True
        except Exception:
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
            # IDirectInputEffect::SetParameters -> vtable index 6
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
        # Try initial device discovery
        self._init_directinput()
        self._last_scan_time = time.perf_counter()
        last_sent_mag = 999999

        while not self._stop_evt.is_set():
            now = time.perf_counter()
            if not self._ready:
                if now - self._last_scan_time > 4.0:
                    self._last_scan_time = now
                    self._init_directinput()
                time.sleep(0.25)
                continue

            with self._lock:
                # Test pulse overrides regular torque for 720ms (left -> right -> center)
                if now < self._test_until:
                    rem = self._test_until - now
                    phase = 1.0 - (rem / 0.72)
                    wave = math.sin(phase * math.pi * 2.0)
                    torque = wave * self._test_strength * (-1.0 if self._test_invert else 1.0)
                elif now - self._last_cmd_time > 0.42:
                    # Safety watchdog: zero torque if browser paused/closed
                    torque = 0.0
                    self._kerb_level = 0.0
                    self._abs_level = 0.0
                    self._impact_level = 0.0
                else:
                    torque = self._target_torque
                    # Blend high-frequency tactile textures (kerb rumble + ABS pulse + impact jolt)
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

            time.sleep(0.008)  # ~120 Hz FFB update loop

        self._apply_magnitude(0)
        self._release_com()
