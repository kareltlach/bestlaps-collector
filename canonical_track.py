"""
BESTLAPS Canonical Track Geometry Engine (v2.15.0)

Garante que a geometria oficial da pista (asfalto, bordas, bounding box fixa)
seja 100% IMUTÁVEL por combinação (sim, track_id), eliminando qualquer
distorção ou reescalonamento da pista ao alternar entre voltas (REF vs CMP).

Pipeline Híbrido (14+ jogos em PC, Xbox e PS5):
  - Camada A (PC nativo): extração direta de arquivos oficiais da pista quando
    disponíveis no disco (ex.: fast_lane.ai do Assetto Corsa, .AIW do LMU/rF2).
  - Camada B (Consoles UDP / Mods / Demais Sims): congelamento canônico
    automático na primeira volta limpa completa (com bounds fixos).
  - Uma vez congelada/publicada, nenhuma volta subsequente altera a geometria.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
import hashlib
import json
import math
import os
import re
import struct
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class TrackBounds:
    min_x: float
    max_x: float
    min_z: float
    max_z: float

    @property
    def mid_x(self) -> float:
        return (self.min_x + self.max_x) * 0.5

    @property
    def mid_z(self) -> float:
        return (self.min_z + self.max_z) * 0.5

    @property
    def span_x(self) -> float:
        return max(1.0, self.max_x - self.min_x)

    @property
    def span_z(self) -> float:
        return max(1.0, self.max_z - self.min_z)


@dataclass
class CanonicalTrackGeometry:
    sim: str
    track_id: str
    layout_id: str
    source: str  # "native_file" | "frozen_clean_lap"
    bounds: TrackBounds
    centerline: List[Dict[str, float]]  # [{"x": ..., "z": ...}]
    track_width_m: float = 12.0
    geometry_hash: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sim": self.sim,
            "track_id": self.track_id,
            "layout_id": self.layout_id,
            "source": self.source,
            "bounds": asdict(self.bounds),
            "centerline": self.centerline,
            "track_width_m": self.track_width_m,
            "geometry_hash": self.geometry_hash,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CanonicalTrackGeometry":
        b = data["bounds"]
        return cls(
            sim=str(data["sim"]),
            track_id=str(data["track_id"]),
            layout_id=str(data.get("layout_id") or ""),
            source=str(data.get("source") or "frozen_clean_lap"),
            bounds=TrackBounds(
                min_x=float(b["min_x"]),
                max_x=float(b["max_x"]),
                min_z=float(b["min_z"]),
                max_z=float(b["max_z"]),
            ),
            centerline=list(data.get("centerline") or []),
            track_width_m=float(data.get("track_width_m") or 12.0),
            geometry_hash=str(data.get("geometry_hash") or ""),
        )


def _compute_bounds(pts: List[Dict[str, float]]) -> TrackBounds:
    xs = [float(p["x"]) for p in pts]
    zs = [float(p["z"]) for p in pts]
    return TrackBounds(min_x=min(xs), max_x=max(xs), min_z=min(zs), max_z=max(zs))


def _compute_geometry_hash(sim: str, track_id: str, pts: List[Dict[str, float]]) -> str:
    h = hashlib.sha256()
    h.update(f"{sim.upper()}|{track_id.lower()}|".encode("utf-8"))
    for p in pts[:200]:
        h.update(f"{round(float(p['x']), 2)},{round(float(p['z']), 2)};".encode("utf-8"))
    return h.hexdigest()[:24]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", (text or "unknown").strip().lower()).strip("_") or "unknown"


# ==============================================================================
# CAMADA A: EXTRATORES NATIVOS (PC)
# ==============================================================================

def parse_ac_fast_lane_ai(file_path: str) -> Optional[List[Dict[str, float]]]:
    """
    Lê pontos (world_x, world_z) do arquivo oficial fast_lane.ai do Assetto Corsa.
    Header: 4 x int32 (headerVersion, detailCount, u1, u2), seguido de detailCount registros
    com 4 floats (x, y, z, dist) + 1 int32 (id) = 20 bytes por ponto.
    """
    if not os.path.isfile(file_path):
        return None
    try:
        with open(file_path, "rb") as fh:
            hdr = fh.read(16)
            if len(hdr) < 16:
                return None
            _, count, _, _ = struct.unpack("<4i", hdr)
            if count < 20 or count > 200_000:
                return None
            pts: List[Dict[str, float]] = []
            step = max(1, count // 600)
            for idx in range(count):
                rec = fh.read(20)
                if len(rec) < 20:
                    break
                if idx % step == 0:
                    x, _y, z, _dist, _id = struct.unpack("<4fi", rec)
                    if math.isfinite(x) and math.isfinite(z):
                        pts.append({"x": round(float(x), 3), "z": round(float(z), 3)})
            return pts if len(pts) >= 20 else None
    except Exception:
        return None


def parse_rf2_lmu_aiw(file_path: str) -> Optional[List[Dict[str, float]]]:
    """
    Lê waypoints oficiais `wp_pos=(x,y,z)` de arquivos .AIW do LMU / rFactor 2.
    """
    if not os.path.isfile(file_path):
        return None
    try:
        pattern = re.compile(r"wp_pos\s*=\s*\(\s*([-+]?\d*\.?\d+)\s*,\s*([-+]?\d*\.?\d+)\s*,\s*([-+]?\d*\.?\d+)\s*\)")
        pts: List[Dict[str, float]] = []
        with open(file_path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if "wp_pos" in line:
                    m = pattern.search(line)
                    if m:
                        x = float(m.group(1))
                        z = float(m.group(3))
                        pts.append({"x": round(x, 3), "z": round(z, 3)})
        return pts if len(pts) >= 20 else None
    except Exception:
        return None


# ==============================================================================
# CAMADA B: CONGELAMENTO CANÔNICO E REPOSITÓRIO IMUTÁVEL
# ==============================================================================

class CanonicalTrackStore:
    """
    Armazena e congela CanonicalTrackGeometry por (sim, track_id).
    Uma vez congelada, nunca é sobrescrita por voltas subsequentes.
    """

    def __init__(self, store_dir: Optional[str] = None) -> None:
        if store_dir:
            self.store_dir = store_dir
        else:
            local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            self.store_dir = os.path.join(local_app, "BESTLAPS", "canonical_tracks")
        self._cache: Dict[str, CanonicalTrackGeometry] = {}

    def _key(self, sim: str, track_id: str, layout_id: str = "") -> str:
        base = f"{_slug(sim)}__{_slug(track_id)}"
        if layout_id:
            base += f"__{_slug(layout_id)}"
        return base

    def _path(self, key: str) -> str:
        return os.path.join(self.store_dir, f"{key}.json")

    def get(self, sim: str, track_id: str, layout_id: str = "") -> Optional[CanonicalTrackGeometry]:
        key = self._key(sim, track_id, layout_id)
        if key in self._cache:
            return self._cache[key]
        p = self._path(key)
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as fh:
                    geom = CanonicalTrackGeometry.from_dict(json.load(fh))
                self._cache[key] = geom
                return geom
            except Exception:
                return None
        return None

    def get_or_freeze(
        self,
        *,
        sim: str,
        track_id: str,
        layout_id: str = "",
        clean_lap_points: Optional[List[Dict[str, Any]]] = None,
        native_file_path: Optional[str] = None,
        track_width_m: float = 12.0,
    ) -> Optional[CanonicalTrackGeometry]:
        """
        Retorna a geometria canônica existente (IMUTÁVEL) ou congela uma nova:
          1. Tenta Camada A (arquivo nativo do jogo, se informado).
          2. Fallback para Camada B (primeira volta limpa completa).
        """
        existing = self.get(sim, track_id, layout_id)
        if existing is not None:
            return existing

        pts: Optional[List[Dict[str, float]]] = None
        source = "frozen_clean_lap"

        if native_file_path:
            low = native_file_path.lower()
            if low.endswith(".ai"):
                pts = parse_ac_fast_lane_ai(native_file_path)
                if pts:
                    source = "native_file"
            elif low.endswith(".aiw"):
                pts = parse_rf2_lmu_aiw(native_file_path)
                if pts:
                    source = "native_file"

        if not pts and clean_lap_points and len(clean_lap_points) >= 20:
            step = max(1, len(clean_lap_points) // 500)
            pts = [
                {"x": round(float(p["x"]), 3), "z": round(float(p["z"]), 3)}
                for idx, p in enumerate(clean_lap_points)
                if idx % step == 0 and math.isfinite(float(p["x"])) and math.isfinite(float(p["z"]))
            ]

        if not pts or len(pts) < 10:
            return None

        bounds = _compute_bounds(pts)
        geom = CanonicalTrackGeometry(
            sim=sim,
            track_id=track_id,
            layout_id=layout_id,
            source=source,
            bounds=bounds,
            centerline=pts,
            track_width_m=track_width_m,
            geometry_hash=_compute_geometry_hash(sim, track_id, pts),
        )
        key = self._key(sim, track_id, layout_id)
        self._cache[key] = geom
        try:
            os.makedirs(self.store_dir, exist_ok=True)
            with open(self._path(key), "w", encoding="utf-8") as fh:
                json.dump(geom.to_dict(), fh, ensure_ascii=False)
        except Exception:
            pass
        return geom
