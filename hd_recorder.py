"""
BESTLAPS - Fase 1: Gravador Local de Telemetria HD (Padrão MoTeC)
- Acumula amostras em alta frequência (até 100Hz–200Hz) por volta sem bloquear o stream ao vivo.
- Calcula automaticamente `suspVel` (mm/s, bump/rebound) a partir da derivada de `suspTravel`.
- Ao finalizar a volta, gera pacote `.blap.gz` (Gzip nível 6), salva cópia local em
  %APPDATA%/BESTLAPS/hd_telemetry/ (resiliência offline) e retorna payload base64 pronto
  para upload ao Supabase Storage (`telemetry-hd`).
"""

from __future__ import annotations

import base64
import gzip
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


class HdLapRecorder:
    def __init__(self, target_hz: int = 100) -> None:
        self.target_hz = max(20, min(500, int(target_hz)))
        self._buffer: List[Dict[str, Any]] = []
        self._last_susp_travel: Optional[List[float]] = None
        self._last_time_ms: Optional[float] = None
        self._active_lap_num: Optional[int] = None
        self._meta: Dict[str, Any] = {}
        self._channels: set[str] = set()

        appdata = os.environ.get("APPDATA") or str(Path.home())
        self.storage_dir = Path(appdata) / "BESTLAPS" / "hd_telemetry"
        try:
            self.storage_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

    def reset(self) -> None:
        self._buffer.clear()
        self._last_susp_travel = None
        self._last_time_ms = None
        self._channels.clear()

    def push_sample(self, point: Dict[str, Any], meta: Dict[str, Any]) -> None:
        """Registra um ponto HD. 100% não-bloqueante e tolerante a canais ausentes."""
        if not point:
            return

        lap_num = meta.get("lapNumber")
        if self._active_lap_num is None:
            self._active_lap_num = lap_num
        self._meta = meta

        sample = dict(point)

        # Deriva automaticamente velocidade de amortecedor (mm/s) se o sim fornecer suspTravel
        susp = sample.get("suspTravel")
        t_ms = sample.get("timeMs")
        if (
            isinstance(susp, (list, tuple))
            and len(susp) == 4
            and isinstance(t_ms, (int, float))
        ):
            self._channels.add("susp_travel")
            if (
                "suspVel" not in sample
                and self._last_susp_travel is not None
                and self._last_time_ms is not None
            ):
                dt_sec = (t_ms - self._last_time_ms) / 1000.0
                if 0.001 <= dt_sec <= 0.5:
                    vel = [
                        round((float(susp[i]) - float(self._last_susp_travel[i])) / dt_sec, 1)
                        for i in range(4)
                    ]
                    sample["suspVel"] = vel
                    self._channels.add("susp_vel")
            self._last_susp_travel = [float(v) for v in susp]
            self._last_time_ms = float(t_ms)

        if "suspVel" in sample:
            self._channels.add("susp_vel")
        if "tyreTempIMO" in sample:
            self._channels.add("tyre_imo")
        if "tyreTempSurf" in sample or "tyreTempCore" in sample:
            self._channels.add("tyre_3layer")
        if "rideHeight" in sample:
            self._channels.add("ride_height")
        if "pitch" in sample or "roll" in sample:
            self._channels.add("pitch_roll")
        if "wheelSlip" in sample:
            self._channels.add("wheel_slip")
        if "wheelLoad" in sample:
            self._channels.add("wheel_load")
        if "finalFF" in sample:
            self._channels.add("ffb_torque")
        if "latG" in sample or "longG" in sample:
            self._channels.add("g_forces")

        self._buffer.append(sample)

        # Limite de segurança (~5 min a 400Hz = 120k pontos — mantém RAM baixa mesmo em voltas longas em Nordschleife!)
        if len(self._buffer) > 120000:
            del self._buffer[:12000]

    def push_samples_batch(self, samples: List[Dict[str, Any]], meta: Dict[str, Any]) -> None:
        """Registra um lote de sub-amostras nativas 400Hz (ex.: Ring Buffer BESTLAPS Evo) sem bloquear."""
        if not samples:
            return
        lap_num = meta.get("lapNumber")
        if self._active_lap_num is None:
            self._active_lap_num = lap_num
        self._meta = meta
        self._channels.update((
            "susp_travel",
            "susp_vel",
            "tyre_3layer",
            "ride_height",
            "pitch_roll",
            "wheel_slip",
            "wheel_load",
            "ffb_torque",
            "g_forces",
            "hd_400hz_native",
        ))
        self._buffer.extend(samples)
        if len(self._buffer) > 120000:
            del self._buffer[:12000]

    def finalize_lap(self, lap_id: str, lap_time_ms: int = 0) -> Optional[Dict[str, Any]]:
        """Compacta a volta atual em .blap.gz, salva backup local e retorna metadados + base64."""
        if len(self._buffer) < 20:
            self.reset()
            return None

        effective_hz = self.target_hz
        if lap_time_ms and lap_time_ms > 1000:
            measured = len(self._buffer) / (lap_time_ms / 1000.0)
            if 1.0 <= measured <= 2000.0:
                effective_hz = int(round(measured))

        packet = {
            "version": 1,
            "game": self._meta.get("game", "ACC"),
            "track": self._meta.get("track", "Unknown"),
            "car": self._meta.get("car", "Unknown"),
            "lapNumber": self._active_lap_num or 0,
            "sampleRateHz": effective_hz,
            "channels": sorted(self._channels),
            "recordedAt": datetime.now(timezone.utc).isoformat(),
            "points": self._buffer,
        }

        raw_bytes = json.dumps(packet, separators=(",", ":")).encode("utf-8")
        gz_bytes = gzip.compress(raw_bytes, compresslevel=3)

        # Backup local offline com rotação (mantém no máximo 15 arquivos recentes)
        try:
            safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(lap_id))
            out_path = self.storage_dir / f"{safe_id}_{int(time.time())}.blap.gz"
            out_path.write_bytes(gz_bytes)
            existing = sorted(self.storage_dir.glob("*.blap.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old_f in existing[15:]:
                old_f.unlink(missing_ok=True)
        except Exception:
            pass

        result = {
            "lapId": lap_id,
            "sampleRateHz": effective_hz,
            "channels": sorted(self._channels),
            "sizeBytes": len(gz_bytes),
            "rawBytes": len(raw_bytes),
            "pointsCount": len(self._buffer),
            "gzipBase64": base64.b64encode(gz_bytes).decode("ascii"),
        }

        self.reset()
        return result
