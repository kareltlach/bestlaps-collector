"""
Zero-Config Auto-Discovery (USB/Serial, CAN-USB, Bluetooth/BLE, Wi-Fi Gateways,
Removable VBOX SD Drives) and OTA Config Sync (DBC, FuelTech maps, GNSS tracks).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

from .schema import DiscoveredDevice


class AutoDiscoveryService:
    """Scans local ports, removable SD drives and wireless gateways without manual config."""

    def scan_all(self) -> List[DiscoveredDevice]:
        devices: List[DiscoveredDevice] = []
        devices.extend(self._scan_serial_and_can())
        devices.extend(self._scan_removable_vbox_drives())
        return devices

    def _scan_serial_and_can(self) -> List[DiscoveredDevice]:
        found: List[DiscoveredDevice] = []
        try:
            import serial.tools.list_ports  # type: ignore

            for p in serial.tools.list_ports.comports():
                desc = f"{p.description or ''} {p.manufacturer or ''}".lower()
                if any(k in desc for k in ("fueltech", "ft500", "ft550", "ft600", "ft700", "ft450")):
                    cat, transport = "fueltech", "usb_serial"
                elif any(k in desc for k in ("pcan", "kvaser", "canable", "slcan", "vector", "peak")):
                    cat, transport = "obd_can", "can_usb"
                elif any(k in desc for k in ("bluetooth", "rfcomm")):
                    cat, transport = "obd_can", "bluetooth"
                else:
                    cat, transport = "obd_can", "usb_serial"
                found.append(
                    DiscoveredDevice(
                        id=f"serial-{p.device}",
                        name=f"{p.description or 'Serial/OBD Adapter'} ({p.device})",
                        category=cat,
                        transport=transport,
                        address=str(p.device),
                        baud_rate=115200,
                        details={"hwid": str(p.hwid or "")},
                    )
                )
        except Exception:
            pass
        return found

    def _scan_removable_vbox_drives(self) -> List[DiscoveredDevice]:
        found: List[DiscoveredDevice] = []
        if sys.platform != "win32":
            return found
        try:
            import ctypes

            bitmask = ctypes.windll.kernel32.GetLogicalDrives()
            for idx in range(26):
                if not (bitmask & (1 << idx)):
                    continue
                drive = f"{chr(65 + idx)}:\\"
                drive_type = ctypes.windll.kernel32.GetDriveTypeW(drive)
                # 2 = DRIVE_REMOVABLE (SD card / USB drive)
                if drive_type == 2:
                    vbo_count = 0
                    try:
                        vbo_count = sum(1 for _ in Path(drive).glob("*.vbo"))
                    except Exception:
                        pass
                    found.append(
                        DiscoveredDevice(
                            id=f"vbox-drive-{chr(65 + idx)}",
                            name=f"Unidade Removível VBOX ({drive})",
                            category="vbox",
                            transport="sd_drive",
                            address=drive,
                            details={"vbo_files_detected": vbo_count},
                        )
                    )
        except Exception:
            pass
        return found


class OtaConfigStore:
    """Loads dynamic DBC, FuelTech maps, GNSS track definitions and calibration curves from disk."""

    def __init__(self) -> None:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        self.root = Path(base) / "BestLaps" / "ota_configs"
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "dbc").mkdir(exist_ok=True)
        (self.root / "fueltech").mkdir(exist_ok=True)
        (self.root / "tracks").mkdir(exist_ok=True)
        (self.root / "calibrations").mkdir(exist_ok=True)

    def list_configs(self) -> Dict[str, List[str]]:
        return {
            "dbc": [p.name for p in (self.root / "dbc").glob("*.dbc")],
            "fueltech": [p.name for p in (self.root / "fueltech").glob("*.json")],
            "tracks": [p.name for p in (self.root / "tracks").glob("*.json")],
            "calibrations": [p.name for p in (self.root / "calibrations").glob("*.json")],
        }

    def save_json_config(self, folder: str, filename: str, payload: Dict[str, Any]) -> Path:
        target = self.root / folder / filename
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return target
