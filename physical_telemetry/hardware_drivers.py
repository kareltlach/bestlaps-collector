"""
Production Hardware Drivers (Async ELM327/STN Serial & Wi-Fi TCP, Native python-can,
and VBOX SD/Folder Watcher) with graceful optional-dependency guards.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .obd_can_collector import STANDARD_OBD_PIDS, parse_supported_pid_bitmask
from .vbox_collector import VboxIncrementalParser


class AsyncElm327Driver:
    """Async ELM327 / STN1110 / STN2120 driver over Wi-Fi TCP (192.168.0.10:35000) or Serial."""

    def __init__(self, host: str = "192.168.0.10", port: int = 35000) -> None:
        self.host = host
        self.port = port
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self.connected: bool = False
        self.supported_pids: List[int] = []

    async def connect_wifi(self, timeout_s: float = 3.0) -> bool:
        try:
            self.reader, self.writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), timeout=timeout_s
            )
            for init_cmd in ("ATZ", "ATE0", "ATL0", "ATS0", "ATH0", "ATSP0"):
                await self.send_command(init_cmd)
            self.connected = True
            await self.discover_supported_pids()
            return True
        except Exception:
            self.connected = False
            return False

    async def send_command(self, cmd: str, timeout_s: float = 1.2) -> str:
        if not self.writer or not self.reader:
            return ""
        self.writer.write(f"{cmd}\r".encode("ascii"))
        await self.writer.drain()
        try:
            raw = await asyncio.wait_for(self.reader.readuntil(b">"), timeout=timeout_s)
            return raw.decode("ascii", errors="ignore").replace(">", "").strip()
        except Exception:
            return ""

    async def discover_supported_pids(self) -> List[int]:
        found: List[int] = []
        for base in (0x00, 0x20, 0x40, 0x60, 0x80, 0xA0, 0xC0):
            resp = await self.send_command(f"01{base:02X}")
            clean = resp.replace(" ", "").upper()
            marker = f"41{base:02X}"
            idx = clean.find(marker)
            if idx == -1 or len(clean) < idx + 12:
                break
            try:
                payload = bytes.fromhex(clean[idx + 4 : idx + 12])
                pids = parse_supported_pid_bitmask(base, payload)
                found.extend(pids)
                if (base + 0x20) not in pids:
                    break
            except ValueError:
                break
        self.supported_pids = found
        return found

    async def poll_pid(self, pid: int) -> Optional[float]:
        pdef = STANDARD_OBD_PIDS.get(pid)
        if not pdef or not self.connected:
            return None
        resp = await self.send_command(f"01{pid:02X}")
        clean = resp.replace(" ", "").upper()
        marker = f"41{pid:02X}"
        idx = clean.find(marker)
        if idx == -1:
            return None
        try:
            data = bytes.fromhex(clean[idx + 4 :])
            return round(pdef.decoder(data), 4)
        except Exception:
            return None

    async def close(self) -> None:
        self.connected = False
        if self.writer:
            try:
                self.writer.close()
                await self.writer.wait_closed()
            except Exception:
                pass


class NativeCanBusDriver:
    """Wrapper over python-can (pcan, kvaser, slcan, socketcan) for 500k–5M CAN/CAN-FD."""

    def __init__(self) -> None:
        self.bus: Any = None
        self.interface: str = ""
        self.channel: str = ""
        self.bitrate: int = 500000

    def open(self, interface: str = "slcan", channel: str = "COM3", bitrate: int = 500000) -> bool:
        try:
            import can  # type: ignore

            self.bus = can.Bus(interface=interface, channel=channel, bitrate=bitrate)
            self.interface = interface
            self.channel = channel
            self.bitrate = bitrate
            return True
        except Exception:
            self.bus = None
            return False

    def read_non_blocking(self, max_frames: int = 32) -> List[tuple[int, bytes]]:
        if self.bus is None:
            return []
        frames: List[tuple[int, bytes]] = []
        for _ in range(max_frames):
            try:
                msg = self.bus.recv(timeout=0.0)
                if msg is None:
                    break
                frames.append((int(msg.arbitration_id), bytes(msg.data)))
            except Exception:
                break
        return frames

    def close(self) -> None:
        if self.bus is not None:
            try:
                self.bus.shutdown()
            except Exception:
                pass
            self.bus = None


class VboxFolderWatcher:
    """Polls configured directories / mounted SD drives for new or growing .vbo files."""

    def __init__(self, parser: VboxIncrementalParser) -> None:
        self.parser = parser

    def scan_folders(self, folders: List[str], on_samples: Callable[[str, List[Dict[str, float]]], None]) -> int:
        total = 0
        for folder in folders:
            root = Path(folder)
            if not root.exists():
                continue
            for vbo in root.glob("*.vbo"):
                rows = self.parser.read_new_samples(vbo)
                if rows:
                    on_samples(vbo.name, rows)
                    total += len(rows)
        return total
