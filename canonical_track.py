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
    left_boundary: List[Dict[str, float]] = None  # type: ignore[assignment]
    right_boundary: List[Dict[str, float]] = None  # type: ignore[assignment]
    track_width_m: float = 12.0
    track_length_m: float = 0.0
    pit_lane_boundary: Optional[List[Dict[str, float]]] = None
    gps_origin: Optional[Dict[str, float]] = None
    markers: Optional[List[Dict[str, Any]]] = None
    geometry_hash: str = ""

    def __post_init__(self) -> None:
        if not self.left_boundary or not self.right_boundary:
            left, right = compute_track_boundaries(self.centerline, self.track_width_m)
            if not self.left_boundary:
                self.left_boundary = left
            if not self.right_boundary:
                self.right_boundary = right
        if self.track_length_m <= 0.0 and len(self.centerline) >= 2:
            self.track_length_m = compute_track_length_m(self.centerline)
        if not self.markers and len(self.centerline) >= 4:
            self.markers = compute_default_markers(self.centerline)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sim": self.sim,
            "track_id": self.track_id,
            "layout_id": self.layout_id,
            "source": self.source,
            "bounds": asdict(self.bounds),
            "centerline": self.centerline,
            "left_boundary": self.left_boundary,
            "right_boundary": self.right_boundary,
            "pit_lane_boundary": self.pit_lane_boundary or [],
            "track_width_m": self.track_width_m,
            "track_length_m": round(self.track_length_m, 2),
            "gps_origin": self.gps_origin,
            "markers": self.markers or [],
            "geometry_hash": self.geometry_hash,
        }

    def to_official_track_payload(self) -> Dict[str, Any]:
        """Payload pronto para upsert imutável na tabela backend `official_tracks`."""
        return {
            "game": self.sim.upper().strip(),
            "track_id": self.track_id.strip().lower(),
            "layout_id": (self.layout_id or "").strip().lower(),
            "source": self.source,
            "centerline": self.centerline,
            "left_boundary": self.left_boundary,
            "right_boundary": self.right_boundary,
            "pit_lane_boundary": self.pit_lane_boundary or [],
            "track_width_m": self.track_width_m,
            "track_length_m": round(self.track_length_m, 2),
            "bounds": asdict(self.bounds),
            "markers": self.markers or [],
            "gps_origin": self.gps_origin,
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
            left_boundary=list(data.get("left_boundary") or []),
            right_boundary=list(data.get("right_boundary") or []),
            pit_lane_boundary=list(data.get("pit_lane_boundary") or []) or None,
            track_width_m=float(data.get("track_width_m") or 12.0),
            track_length_m=float(data.get("track_length_m") or 0.0),
            gps_origin=data.get("gps_origin"),
            markers=list(data.get("markers") or []) or None,
            geometry_hash=str(data.get("geometry_hash") or ""),
        )


def compute_track_length_m(pts: List[Dict[str, float]]) -> float:
    if len(pts) < 2:
        return 0.0
    total = 0.0
    for i in range(len(pts) - 1):
        dx = float(pts[i + 1]["x"]) - float(pts[i]["x"])
        dz = float(pts[i + 1]["z"]) - float(pts[i]["z"])
        total += math.hypot(dx, dz)
    # Close loop if end is reasonably close to start
    close_d = math.hypot(float(pts[-1]["x"]) - float(pts[0]["x"]), float(pts[-1]["z"]) - float(pts[0]["z"]))
    if close_d < max(150.0, total * 0.1):
        total += close_d
    return total


def compute_track_boundaries(
    centerline: List[Dict[str, float]],
    track_width_m: float = 12.0,
) -> Tuple[List[Dict[str, float]], List[Dict[str, float]]]:
    """
    Calcula polígonos fechados `left_boundary` e `right_boundary` em metros reais
    a partir da centerline (usando largura por ponto `wl`/`wr` quando disponível,
    ou `track_width_m / 2` como fallback constante).
    """
    n = len(centerline)
    if n < 3:
        return [], []
    half_default = max(3.5, float(track_width_m) * 0.5)
    left: List[Dict[str, float]] = []
    right: List[Dict[str, float]] = []
    for i in range(n):
        prev_p = centerline[(i - 1) % n]
        curr_p = centerline[i]
        next_p = centerline[(i + 1) % n]
        tx = float(next_p["x"]) - float(prev_p["x"])
        tz = float(next_p["z"]) - float(prev_p["z"])
        tlen = math.hypot(tx, tz)
        if tlen < 1e-6:
            nx, nz = 0.0, 1.0
        else:
            # Left normal (-tz, tx) / tlen
            nx, nz = -tz / tlen, tx / tlen
        wl = float(curr_p.get("wl", half_default))
        wr = float(curr_p.get("wr", half_default))
        cx = float(curr_p["x"])
        cy = float(curr_p.get("y", 0.0))
        cz = float(curr_p["z"])
        left.append({"x": round(cx + nx * wl, 3), "y": round(cy, 3), "z": round(cz + nz * wl, 3)})
        right.append({"x": round(cx - nx * wr, 3), "y": round(cy, 3), "z": round(cz - nz * wr, 3)})
    return left, right


class VariableWidthBoundaryAccumulator:
    """
    Acumulador de bordas esquerda e direita reais com largura variável ponto a ponto
    ao longo de `lap_dist_pct` (0.0..1.0) para todos os 14+ simuladores (PC, Xbox, PS5).

    Modo 1 (Nativo): quando o simulador fornece `track_width_left` / `track_width_right`
    (ou `dist_to_left_edge` / `dist_to_right_edge`), calcula diretamente `left_point` e
    `right_point` perpendiculares à tangente do segmento.

    Modo 2 (Envelope On-Track): quando o simulador fornece apenas `(x, y, z)` + `on_track`,
    refina incrementalmente o envelope lateral máximo válido (esquerda/direita) em relação
    ao eixo central sem nunca aceitar amostras off-track/inválidas.
    """

    def __init__(self, centerline: List[Dict[str, float]], default_half_width_m: float = 6.0) -> None:
        self.centerline = centerline
        self.n = len(centerline)
        self.default_half_width_m = max(3.0, float(default_half_width_m))
        self.normals: List[Tuple[float, float]] = []
        self.max_left_offset: List[float] = [self.default_half_width_m] * self.n
        self.max_right_offset: List[float] = [self.default_half_width_m] * self.n
        self.native_locked: List[bool] = [False] * self.n

        for i in range(self.n):
            prev_p = centerline[(i - 1) % self.n]
            next_p = centerline[(i + 1) % self.n]
            tx = float(next_p["x"]) - float(prev_p["x"])
            tz = float(next_p["z"]) - float(prev_p["z"])
            tlen = math.hypot(tx, tz)
            if tlen < 1e-6:
                self.normals.append((0.0, 1.0))
            else:
                self.normals.append((-tz / tlen, tx / tlen))

    def _bin_index(self, lap_dist_pct: float) -> int:
        pct = max(0.0, min(0.999999, float(lap_dist_pct)))
        return int(pct * self.n) % self.n

    def ingest_sample(
        self,
        *,
        lap_dist_pct: float,
        x: float,
        y: float = 0.0,
        z: float,
        on_track: bool = True,
        track_width_left: Optional[float] = None,
        track_width_right: Optional[float] = None,
        car_half_width_m: float = 1.0,
    ) -> None:
        if self.n < 3 or not on_track:
            return
        if not (math.isfinite(x) and math.isfinite(z) and math.isfinite(lap_dist_pct)):
            return

        idx = self._bin_index(lap_dist_pct)
        c = self.centerline[idx]
        nx, nz = self.normals[idx]

        # Lateral projection of car position relative to centerline (+ = left, - = right)
        lat = (x - float(c["x"])) * nx + (z - float(c["z"])) * nz

        # Mode 1: Simulator natively exposes distances to left & right track limits
        if (
            track_width_left is not None
            and track_width_right is not None
            and math.isfinite(track_width_left)
            and math.isfinite(track_width_right)
            and track_width_left > 0.5
            and track_width_right > 0.5
        ):
            self.max_left_offset[idx] = max(2.0, lat + float(track_width_left))
            self.max_right_offset[idx] = max(2.0, -lat + float(track_width_right))
            self.native_locked[idx] = True
            return

        # Mode 2: Incremental on-track lateral envelope expansion (never shrinks below valid extreme)
        if not self.native_locked[idx]:
            if lat + car_half_width_m > self.max_left_offset[idx] and lat < 25.0:
                self.max_left_offset[idx] = lat + car_half_width_m
            if -lat + car_half_width_m > self.max_right_offset[idx] and -lat < 25.0:
                self.max_right_offset[idx] = -lat + car_half_width_m

    def export_boundaries(self) -> Tuple[List[Dict[str, float]], List[Dict[str, float]]]:
        left: List[Dict[str, float]] = []
        right: List[Dict[str, float]] = []
        for i in range(self.n):
            c = self.centerline[i]
            cx = float(c["x"])
            cy = float(c.get("y", 0.0))
            cz = float(c["z"])
            nx, nz = self.normals[i]
            wl = self.max_left_offset[i]
            wr = self.max_right_offset[i]
            left.append({"x": round(cx + nx * wl, 3), "y": round(cy, 3), "z": round(cz + nz * wl, 3)})
            right.append({"x": round(cx - nx * wr, 3), "y": round(cy, 3), "z": round(cz - nz * wr, 3)})
        return left, right


def compute_default_markers(centerline: List[Dict[str, float]]) -> List[Dict[str, Any]]:
    """Ancora marcadores oficiais S/F, S1, S2, S3 sobre o eixo oficial da pista."""
    n = len(centerline)
    if n < 4:
        return []
    return [
        {"type": "SF", "label": "S/F", "pct": 0.0, "x": centerline[0]["x"], "z": centerline[0]["z"]},
        {"type": "S1", "label": "S1", "pct": 0.333, "x": centerline[n // 3]["x"], "z": centerline[n // 3]["z"]},
        {"type": "S2", "label": "S2", "pct": 0.667, "x": centerline[(2 * n) // 3]["x"], "z": centerline[(2 * n) // 3]["z"]},
    ]


def sanitize_world_coords(
    x: Any,
    y: Any,
    z: Any,
    prev_x: Optional[float] = None,
    prev_z: Optional[float] = None,
    max_step_m: float = 250.0,
) -> Optional[Tuple[float, float, float]]:
    """
    Valida coordenadas reais (world_x, world_y, world_z) em metros para qualquer um dos 14+ simuladores,
    descartando NaN/Inf e saltos espúrios (teleporte/reset de sessão).
    """
    try:
        fx, fy, fz = float(x), float(y), float(z)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(fx) and math.isfinite(fy) and math.isfinite(fz)):
        return None
    if prev_x is not None and prev_z is not None:
        if math.hypot(fx - prev_x, fz - prev_z) > max_step_m:
            return None
    return (round(fx, 3), round(fy, 3), round(fz, 3))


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
