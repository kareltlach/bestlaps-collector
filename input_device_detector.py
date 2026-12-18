"""
BESTLAPS Real Input Device Detector (Windows HID / WinMM / Registry OEMName / XInput)

Identifica com precisão por volta:
  - device_type:  "wheel" | "gamepad" | "keyboard_mouse"
  - device_brand: ex. "Simagic", "Fanatec", "Moza", "Logitech", "Thrustmaster", "Xbox", "PlayStation"
  - device_model: ex. "Alpha Mini", "Alpha U", "CSL DD", "R9", "G29", "DualSense"
  - device_label: ex. "Volante · Simagic Alpha Mini", "Controle · Xbox Series X|S", "Mouse / Teclado"

Resolve definitivamente o problema de volantes Direct Drive (ex.: Simagic) caírem como "Mouse":
  1. Resolve o nome real do dispositivo via VID/PID + Registry OEMName (em vez de confiar no
     genérico "Microsoft PC-joystick driver" retornado pelo WinMM joyGetDevCapsW).
  2. Monitora atividade real de eixos/botões de volantes via joyGetPosEx (além de XInput e teclado).
  3. Aplica prioridade estrita por volta: se houve atividade real de Volante (ou Controle),
     cliques esporádicos de mouse ou atalhos de teclado NUNCA sobrescrevem a volta para Mouse.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
import re
import sys
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class DetectedInputDevice:
    device_type: str   # "wheel" | "gamepad" | "keyboard_mouse"
    device_brand: str  # e.g. "Simagic", "Logitech", "Xbox", ""
    device_model: str  # e.g. "Alpha Mini", "G29", "Series X|S", ""
    device_label: str  # e.g. "Volante · Simagic Alpha Mini"
    legacy_name: str   # "Volante" | "Controle" | "Mouse / Teclado"
    vid: int = 0
    pid: int = 0
    raw_name: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# Known USB Vendor IDs -> (device_type, brand)
KNOWN_VID_MAP: Dict[int, Tuple[str, str]] = {
    # Steering wheels & sim racing ecosystems
    0x3670: ("wheel", "Simagic"),       # Simagic Alpha Evo / GT Neo / Neo X / P1000 / P2000
    0x0EB7: ("wheel", "Fanatec"),       # Fanatec CSL DD / ClubSport / Podium
    0x346E: ("wheel", "Moza"),          # Moza R3 / R5 / R9 / R12 / R16 / R21
    0x2433: ("wheel", "Asetek"),        # Asetek La Prima / Forte / Invicta
    0x1DD2: ("wheel", "Simucube"),      # Simucube 2 Sport / Pro / Ultimate
    0x044F: ("wheel", "Thrustmaster"),  # Thrustmaster T300 / T818 / T-GT / TS-PC / T248
    0x046D: ("wheel", "Logitech"),      # Logitech G29 / G920 / G923 / G PRO (disambiguated vs gamepad below)
    # Gamepads
    0x045E: ("gamepad", "Xbox"),
    0x054C: ("gamepad", "PlayStation"),
    0x2DC8: ("gamepad", "8BitDo"),
    0x057E: ("gamepad", "Nintendo"),
}

# Known (VID, PID) exact overrides -> (device_type, brand, model)
KNOWN_VID_PID_MAP: Dict[Tuple[int, int], Tuple[str, str, str]] = {
    # Simagic (STMicroelectronics VID 0x0483, MCS 0x16D0, and native Simagic 0x3670)
    (0x0483, 0x0522): ("wheel", "Simagic", "Alpha"),
    (0x16D0, 0x0D5A): ("wheel", "Simagic", "M10"),
    (0x3670, 0x0500): ("wheel", "Simagic", "Alpha Evo Sport"),
    (0x3670, 0x0501): ("wheel", "Simagic", "Alpha Evo"),
    (0x3670, 0x0502): ("wheel", "Simagic", "Alpha Evo Pro"),
    # Fanatec
    (0x0EB7, 0x0020): ("wheel", "Fanatec", "CSL DD / GT DD Pro"),
    (0x0EB7, 0x0006): ("wheel", "Fanatec", "Podium DD1"),
    (0x0EB7, 0x0007): ("wheel", "Fanatec", "Podium DD2"),
    (0x0EB7, 0x0024): ("wheel", "Fanatec", "ClubSport DD"),
    # Moza
    (0x346E, 0x0000): ("wheel", "Moza", "R16 / R21"),
    (0x346E, 0x0002): ("wheel", "Moza", "R9"),
    (0x346E, 0x0004): ("wheel", "Moza", "R5"),
    (0x346E, 0x0005): ("wheel", "Moza", "R3"),
    (0x346E, 0x0006): ("wheel", "Moza", "R12"),
    # Logitech
    (0x046D, 0xC24F): ("wheel", "Logitech", "G29"),
    (0x046D, 0xC262): ("wheel", "Logitech", "G920"),
    (0x046D, 0xC266): ("wheel", "Logitech", "G923"),
    (0x046D, 0xC26E): ("wheel", "Logitech", "G923"),
    (0x046D, 0xC268): ("wheel", "Logitech", "G PRO Racing Wheel"),
    (0x046D, 0xC29B): ("wheel", "Logitech", "G27"),
    (0x046D, 0xC299): ("wheel", "Logitech", "G25"),
    # PlayStation
    (0x054C, 0x0CE6): ("gamepad", "PlayStation", "DualSense"),
    (0x054C, 0x0DF2): ("gamepad", "PlayStation", "DualSense Edge"),
    (0x054C, 0x09CC): ("gamepad", "PlayStation", "DualShock 4"),
    (0x054C, 0x05C4): ("gamepad", "PlayStation", "DualShock 4"),
    # Xbox
    (0x045E, 0x0B12): ("gamepad", "Xbox", "Series X|S Controller"),
    (0x045E, 0x0B13): ("gamepad", "Xbox", "Series X|S Wireless"),
    (0x045E, 0x02EA): ("gamepad", "Xbox", "One Controller"),
    (0x045E, 0x028E): ("gamepad", "Xbox", "360 Controller"),
}

WHEEL_BRAND_PATTERNS: List[Tuple[str, str]] = [
    ("simagic", "Simagic"),
    ("fanatec", "Fanatec"),
    ("moza", "Moza"),
    ("logitech", "Logitech"),
    ("thrustmaster", "Thrustmaster"),
    ("simucube", "Simucube"),
    ("asetek", "Asetek"),
    ("cammus", "Cammus"),
    ("pxn", "PXN"),
    ("vrs", "VRS"),
    ("conspit", "Conspit"),
    ("heusinkveld", "Heusinkveld"),
]

WHEEL_KEYWORDS = (
    "wheel", "volante", "steering", "direct drive", "alpha mini", "alpha evo", "alpha u",
    "simagic", "fanatec", "csl dd", "podium", "moza", "g29", "g920", "g923", "g pro",
    "t300", "t248", "t150", "t128", "t500", "t818", "ts-pc", "ts-xw", "t-gt",
    "simucube", "asetek", "cammus", "pxn", "vrs",
)

GAMEPAD_BRAND_PATTERNS: List[Tuple[str, str]] = [
    ("xbox", "Xbox"),
    ("dualsense", "PlayStation"),
    ("dualshock", "PlayStation"),
    ("playstation", "PlayStation"),
    ("wireless controller", "PlayStation"),
    ("8bitdo", "8BitDo"),
    ("nintendo", "Nintendo"),
    ("gamesir", "GameSir"),
]

GAMEPAD_KEYWORDS = (
    "xbox", "controller", "gamepad", "dualsense", "dualshock",
    "wireless controller", "playstation", "8bitdo", "xinput", "gamesir",
)


def _format_label(device_type: str, brand: str, model: str) -> Tuple[str, str]:
    if device_type == "wheel":
        legacy = "Volante"
        detail = " ".join(p for p in (brand, model) if p).strip()
        return (f"Volante · {detail}" if detail else "Volante", legacy)
    if device_type == "gamepad":
        legacy = "Controle"
        detail = " ".join(p for p in (brand, model) if p).strip()
        return (f"Controle · {detail}" if detail else "Controle", legacy)
    return ("Mouse / Teclado", "Mouse / Teclado")


def _extract_model_from_name(raw_name: str, brand: str) -> str:
    cleaned = re.sub(r"\s+", " ", (raw_name or "").strip())
    if not cleaned:
        return ""
    if cleaned.lower() in ("microsoft pc-joystick driver", "usb joystick", "hid-compliant game controller"):
        return ""
    if brand:
        # Remove leading/duplicate brand token to isolate the model
        pattern = re.compile(rf"\b{re.escape(brand)}\b", re.IGNORECASE)
        model = re.sub(r"\s+", " ", pattern.sub("", cleaned)).strip(" -_·")
        return model
    return cleaned


def classify_hid_device(raw_name: str = "", vid: int = 0, pid: int = 0) -> DetectedInputDevice:
    """
    Classifica qualquer periférico a partir de (raw_name, vid, pid) preservando
    tipo, marca e modelo exatos (incluindo Simagic e todas as marcas de volantes/controles).
    """
    name = (raw_name or "").strip()
    low = name.lower()

    # 1. Exact (VID, PID) match first
    if (vid, pid) in KNOWN_VID_PID_MAP:
        dtype, brand, default_model = KNOWN_VID_PID_MAP[(vid, pid)]
        extracted = _extract_model_from_name(name, brand)
        model = extracted or default_model
        label, legacy = _format_label(dtype, brand, model)
        return DetectedInputDevice(
            device_type=dtype,
            device_brand=brand,
            device_model=model,
            device_label=label,
            legacy_name=legacy,
            vid=vid,
            pid=pid,
            raw_name=name,
        )

    # 2. Name keyword matching for wheels
    if any(k in low for k in WHEEL_KEYWORDS):
        brand = ""
        for kw, bname in WHEEL_BRAND_PATTERNS:
            if kw in low:
                brand = bname
                break
        if not brand and vid in KNOWN_VID_MAP:
            brand = KNOWN_VID_MAP[vid][1]
        model = _extract_model_from_name(name, brand)
        label, legacy = _format_label("wheel", brand, model)
        return DetectedInputDevice(
            device_type="wheel",
            device_brand=brand,
            device_model=model,
            device_label=label,
            legacy_name=legacy,
            vid=vid,
            pid=pid,
            raw_name=name,
        )

    # 3. Name keyword matching for gamepads
    if any(k in low for k in GAMEPAD_KEYWORDS):
        brand = ""
        for kw, bname in GAMEPAD_BRAND_PATTERNS:
            if kw in low:
                brand = bname
                break
        if not brand and vid in KNOWN_VID_MAP:
            brand = KNOWN_VID_MAP[vid][1]
        model = _extract_model_from_name(name, brand)
        label, legacy = _format_label("gamepad", brand, model)
        return DetectedInputDevice(
            device_type="gamepad",
            device_brand=brand,
            device_model=model,
            device_label=label,
            legacy_name=legacy,
            vid=vid,
            pid=pid,
            raw_name=name,
        )

    # 4. Vendor ID fallback (handles generic "Microsoft PC-joystick driver" names for Simagic, Fanatec, Moza, etc.)
    if vid in KNOWN_VID_MAP:
        dtype, brand = KNOWN_VID_MAP[vid]
        model = _extract_model_from_name(name, brand)
        label, legacy = _format_label(dtype, brand, model)
        return DetectedInputDevice(
            device_type=dtype,
            device_brand=brand,
            device_model=model,
            device_label=label,
            legacy_name=legacy,
            vid=vid,
            pid=pid,
            raw_name=name,
        )

    # 5. Unknown HID joystick/controller fallback: preserve OS name as gamepad rather than misclassifying as Mouse
    if name and low not in ("microsoft pc-joystick driver", "keyboard", "mouse", "mouse / teclado", "teclado"):
        label, legacy = _format_label("gamepad", "", name)
        return DetectedInputDevice(
            device_type="gamepad",
            device_brand="",
            device_model=name,
            device_label=label,
            legacy_name=legacy,
            vid=vid,
            pid=pid,
            raw_name=name,
        )

    label, legacy = _format_label("keyboard_mouse", "", "")
    return DetectedInputDevice(
        device_type="keyboard_mouse",
        device_brand="",
        device_model="",
        device_label=label,
        legacy_name=legacy,
        vid=vid,
        pid=pid,
        raw_name=name,
    )


def _lookup_windows_oem_name(vid: int, pid: int) -> str:
    """Resolve real USB product name from Windows Registry OEMName when WinMM returns generic name."""
    if sys.platform != "win32" or vid <= 0:
        return ""
    try:
        import winreg  # type: ignore[import-not-found]

        subkey = rf"System\CurrentControlSet\Control\MediaProperties\PrivateProperties\Joystick\OEM\VID_{vid:04X}&PID_{pid:04X}"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "OEMName")
                    if isinstance(val, str) and val.strip():
                        return val.strip()
            except OSError:
                continue
    except Exception:
        pass
    return ""


def enumerate_windows_devices() -> List[Tuple[int, DetectedInputDevice]]:
    """Lista dispositivos WinMM/DirectInput conectados com resolução real de VID/PID + OEMName."""
    devices: List[Tuple[int, DetectedInputDevice]] = []
    if sys.platform != "win32":
        return devices
    try:
        import ctypes

        class _JOYCAPSW(ctypes.Structure):
            _fields_ = [
                ("wMid", ctypes.c_ushort),
                ("wPid", ctypes.c_ushort),
                ("szPname", ctypes.c_wchar * 32),
                ("wXmin", ctypes.c_uint),
                ("wXmax", ctypes.c_uint),
                ("wYmin", ctypes.c_uint),
                ("wYmax", ctypes.c_uint),
                ("wZmin", ctypes.c_uint),
                ("wZmax", ctypes.c_uint),
                ("wNumButtons", ctypes.c_uint),
                ("wPeriodMin", ctypes.c_uint),
                ("wPeriodMax", ctypes.c_uint),
                ("wRmin", ctypes.c_uint),
                ("wRmax", ctypes.c_uint),
                ("wUmin", ctypes.c_uint),
                ("wUmax", ctypes.c_uint),
                ("wVmin", ctypes.c_uint),
                ("wVmax", ctypes.c_uint),
                ("wCaps", ctypes.c_uint),
                ("wMaxAxes", ctypes.c_uint),
                ("wNumAxes", ctypes.c_uint),
                ("wMaxButtons", ctypes.c_uint),
                ("szRegKey", ctypes.c_wchar * 32),
                ("szOEMVxD", ctypes.c_wchar * 260),
            ]

        winmm = ctypes.windll.winmm
        num_devs = min(16, int(winmm.joyGetNumDevs()))
        caps = _JOYCAPSW()
        for j_id in range(num_devs):
            if winmm.joyGetDevCapsW(j_id, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                vid = int(caps.wMid)
                pid = int(caps.wPid)
                oem_name = _lookup_windows_oem_name(vid, pid)
                raw_name = oem_name or (caps.szPname or "").strip()
                dev = classify_hid_device(raw_name=raw_name, vid=vid, pid=pid)
                devices.append((j_id, dev))
    except Exception:
        pass
    return devices


class LapInputDeviceTracker:
    """
    Rastreador de atividade real por volta com prioridade estrita:
      Volante > Controle > Mouse / Teclado.
    Cliques esporádicos de mouse ou atalhos de teclado durante uma volta de volante
    ou controle NUNCA sobrescrevem o dispositivo principal da volta.
    """

    def __init__(self) -> None:
        self.reset_lap()
        self._last_axes: Dict[int, Tuple[int, int, int, int]] = {}
        self._cached_devices: List[Tuple[int, DetectedInputDevice]] = []
        self._last_enum_ts: float = 0.0
        self._xinput_dll: Any = None
        self._xinput_checked: bool = False
        self._xinput_buf: Any = None

    def reset_lap(self) -> None:
        self._wheel_hits: int = 0
        self._gamepad_hits: int = 0
        self._kb_mouse_hits: int = 0
        self._active_wheel: Optional[DetectedInputDevice] = None
        self._active_gamepad: Optional[DetectedInputDevice] = None

    def record_activity(self, device: DetectedInputDevice, weight: int = 1) -> None:
        w = max(1, int(weight))
        if device.device_type == "wheel":
            self._wheel_hits += w
            self._active_wheel = device
        elif device.device_type == "gamepad":
            self._gamepad_hits += w
            self._active_gamepad = device
        else:
            self._kb_mouse_hits += w

    def poll_windows_activity(self) -> None:
        """Poll real axis/button deltas for DirectInput/HID wheels, XInput gamepads, and keyboard."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            import struct

            # 1. Poll DirectInput / WinMM devices (wheels & non-XInput gamepads) via joyGetPosEx
            class _JOYINFOEX(ctypes.Structure):
                _fields_ = [
                    ("dwSize", ctypes.c_uint32),
                    ("dwFlags", ctypes.c_uint32),
                    ("dwXpos", ctypes.c_uint32),
                    ("dwYpos", ctypes.c_uint32),
                    ("dwZpos", ctypes.c_uint32),
                    ("dwRpos", ctypes.c_uint32),
                    ("dwUpos", ctypes.c_uint32),
                    ("dwVpos", ctypes.c_uint32),
                    ("dwButtons", ctypes.c_uint32),
                    ("dwButtonNumber", ctypes.c_uint32),
                    ("dwPOV", ctypes.c_uint32),
                    ("dwReserved1", ctypes.c_uint32),
                    ("dwReserved2", ctypes.c_uint32),
                ]

            winmm = ctypes.windll.winmm
            info = _JOYINFOEX()
            info.dwSize = ctypes.sizeof(_JOYINFOEX)
            info.dwFlags = 0x00FF  # JOY_RETURNALL

            import time as _t
            now_m = _t.monotonic()
            if not self._cached_devices or (now_m - self._last_enum_ts) > 30.0:
                self._cached_devices = enumerate_windows_devices()
                self._last_enum_ts = now_m

            for j_id, dev in self._cached_devices:
                if winmm.joyGetPosEx(j_id, ctypes.byref(info)) == 0:
                    curr = (int(info.dwXpos), int(info.dwYpos), int(info.dwZpos), int(info.dwButtons))
                    prev = self._last_axes.get(j_id)
                    self._last_axes[j_id] = curr
                    if prev is not None:
                        axis_delta = abs(curr[0] - prev[0]) + abs(curr[1] - prev[1]) + abs(curr[2] - prev[2])
                        if axis_delta > 600 or curr[3] != 0:
                            self.record_activity(dev)

            # 2. Poll XInput gamepads (cached DLL handle — zero LoadLibrary overhead during racing!)
            if not self._xinput_checked:
                self._xinput_checked = True
                for dll_name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
                    try:
                        self._xinput_dll = ctypes.windll.LoadLibrary(dll_name)
                        self._xinput_buf = ctypes.create_string_buffer(16)
                        break
                    except Exception:
                        continue
            if self._xinput_dll is not None and self._xinput_buf is not None:
                try:
                    for idx in range(4):
                        if self._xinput_dll.XInputGetState(idx, self._xinput_buf) == 0:
                            _pkt, buttons, lt, rt, lx, ly, rx, ry = struct.unpack("<IHBBhhhh", self._xinput_buf.raw[:16])
                            if (
                                buttons != 0
                                or lt > 25
                                or rt > 25
                                or abs(lx) > 7000
                                or abs(ly) > 7000
                                or abs(rx) > 7000
                                or abs(ry) > 7000
                            ):
                                self.record_activity(
                                    classify_hid_device(raw_name="Xbox Controller", vid=0x045E, pid=0x0B12)
                                )
                                break
                except Exception:
                    pass

            # 3. Poll driving keyboard keys (W/A/S/D + Arrows)
            user32 = ctypes.windll.user32
            for vk in (0x57, 0x41, 0x53, 0x44, 0x25, 0x26, 0x27, 0x28):
                if user32.GetAsyncKeyState(vk) & 0x8000:
                    self.record_activity(classify_hid_device(raw_name="Keyboard"))
                    break
        except Exception:
            pass

    def resolve_lap_device(
        self,
        connected_devices: Optional[List[DetectedInputDevice]] = None,
        distinct_steers: int = 0,
        binary_pedal_ratio: float = 0.0,
    ) -> DetectedInputDevice:
        """
        Resolve o dispositivo principal da volta com prioridade estrita:
          1. Atividade real de Volante durante a volta (imune a cliques de mouse/atalhos).
          2. Atividade real de Controle durante a volta (imune a cliques de mouse/atalhos).
          3. Volante conectado com esterço analógico detectado na volta.
          4. Controle conectado com esterço analógico detectado na volta.
          5. Mouse / Teclado.
        """
        # 1. Real wheel activity ALWAYS wins over sporadic mouse/keyboard hits
        if self._wheel_hits > 0 and self._active_wheel is not None:
            return self._active_wheel

        # 2. Real gamepad activity ALWAYS wins over sporadic mouse/keyboard hits
        if self._gamepad_hits > 0 and self._active_gamepad is not None:
            return self._active_gamepad

        # 3. Connected hardware fallback when analog steering was used
        devs = connected_devices if connected_devices is not None else [d for _, d in enumerate_windows_devices()]
        wheels = [d for d in devs if d.device_type == "wheel"]
        gamepads = [d for d in devs if d.device_type == "gamepad"]

        if self._kb_mouse_hits == 0 or distinct_steers >= 40:
            if wheels:
                return wheels[0]
            if gamepads:
                return gamepads[0]

        # 4. Pure keyboard / mouse fallback
        return classify_hid_device(raw_name="Mouse / Teclado")
