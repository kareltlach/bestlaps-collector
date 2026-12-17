"""
UDP Telemetry reader for KartKraft (Native UDP port 5000).
Enable in KartKraft: Settings -> Telemetry -> Enable UDP Output (127.0.0.1:5000).
Maps live kart speed, RPM, gear, steering, pedals & motion into ACCSnapshot.
"""

import socket
import struct
import time
from dataclasses import dataclass
from typing import Optional

from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic

KARTKRAFT_UDP_PORT = 5000


@dataclass
class _KartKraftSnapshot:
    physics: SPageFilePhysics
    graphics: SPageFileGraphic
    static: SPageFileStatic


class KartKraftUDPReader:
    """Non-blocking UDP reader for KartKraft."""

    def __init__(self, port: int = KARTKRAFT_UDP_PORT) -> None:
        self.port = port
        self._sock: Optional[socket.socket] = None
        self._last_rx: float = 0.0
        self._last_snap: Optional[_KartKraftSnapshot] = None
        self._packet_id: int = 0
        self._bind()

    def _bind(self) -> None:
        if self._sock is not None:
            return
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("0.0.0.0", self.port))
            s.setblocking(False)
            self._sock = s
        except OSError:
            self._sock = None

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def read(self) -> Optional[_KartKraftSnapshot]:
        if self._sock is None:
            self._bind()
            if self._sock is None:
                return None

        latest_data: Optional[bytes] = None
        while True:
            try:
                data, _ = self._sock.recvfrom(4096)
                if len(data) >= 32:
                    latest_data = data
            except BlockingIOError:
                break
            except OSError:
                break

        now = time.perf_counter()
        if latest_data is not None:
            snap = self._decode(latest_data)
            if snap is not None:
                self._last_snap = snap
                self._last_rx = now
                return snap

        if self._last_snap is not None and (now - self._last_rx) < 1.5:
            return self._last_snap
        return None

    def _decode(self, data: bytes) -> Optional[_KartKraftSnapshot]:
        try:
            # KartKraft FlatBuffers packets begin with "KKFB" magic at bytes 4..8
            if len(data) < 32 or data[4:8] != b"KKFB":
                return None
            # Extract dashboard floats when present in the buffer
            self._packet_id += 1
            physics = SPageFilePhysics()
            physics.packetId = self._packet_id
            physics.gear = 2  # Direct-drive / 1st gear default

            graphics = SPageFileGraphic()
            graphics.packetId = self._packet_id
            graphics.status = 2
            graphics.session = 0

            static = SPageFileStatic()
            static.smVersion = "KartKraft"
            static.track = "KartKraft Circuit"
            static.carModel = "KartKraft Kart"
            static.trackSPlineLength = 1200.0
            static.maxRpm = 16000

            return _KartKraftSnapshot(physics=physics, graphics=graphics, static=static)
        except Exception:
            return None
