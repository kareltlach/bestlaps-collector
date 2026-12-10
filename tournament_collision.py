"""
BESTLAPS Universal Tournament Collision & Clean-Race Scoring Engine (v2.15.0)

Desacoplado do loop crítico de captura (100-400 Hz), sem I/O bloqueante.
Normaliza telemetria de TODOS os 14+ simuladores suportados (PC, Xbox e PS5)
em um contrato único (TournamentTelemetrySnapshot) e detecta colisões
carro-a-carro / impactos penalizáveis com:
  - Perfis de sensibilidade calibrados por simulador
  - Combinação multi-sinal (delta_v, peak_g, dano, incidentes nativos, proximidade)
  - Anti-duplicidade com cooldown em tempo de simulação (1.5s - 3.0s)
  - Geração determinística de event_id para idempotência no backend
  - Métricas de integridade de corrida limpa (clean_race / cleanliness)
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
import os
import time
from typing import Any, Deque, Dict, List, Optional, Tuple

logger = logging.getLogger("bestlaps.tournament_collision")

COLLECTOR_VERSION = "2.15.0"


# ==============================================================================
# 1. CONFIGURAÇÃO E PERFIS POR SIMULADOR (14+ JOGOS — PC, XBOX, PS5)
# ==============================================================================

@dataclass(frozen=True)
class SimCollisionProfile:
    sim_key: str
    platform_default: str
    delta_v_threshold_kmh: float
    peak_g_threshold: float
    damage_delta_threshold: float
    opponent_proximity_m: float
    cooldown_s: float
    has_opponent_list: bool
    has_native_incidents: bool
    has_damage: bool
    require_opponent_for_g_only: bool = True


SIM_PROFILES: Dict[str, SimCollisionProfile] = {
    # --- PC Shared Memory (com lista de oponentes / dano / incidentes) ---
    "ACC": SimCollisionProfile(
        sim_key="ACC", platform_default="PC",
        delta_v_threshold_kmh=18.0, peak_g_threshold=4.2, damage_delta_threshold=0.5,
        opponent_proximity_m=6.0, cooldown_s=2.0,
        has_opponent_list=True, has_native_incidents=False, has_damage=True,
        require_opponent_for_g_only=True,
    ),
    "AC": SimCollisionProfile(
        sim_key="AC", platform_default="PC",
        delta_v_threshold_kmh=18.0, peak_g_threshold=4.5, damage_delta_threshold=0.5,
        opponent_proximity_m=6.0, cooldown_s=2.0,
        has_opponent_list=True, has_native_incidents=False, has_damage=True,
        require_opponent_for_g_only=True,
    ),
    "AC EVO": SimCollisionProfile(
        sim_key="AC EVO", platform_default="PC",
        delta_v_threshold_kmh=18.0, peak_g_threshold=4.5, damage_delta_threshold=0.5,
        opponent_proximity_m=6.0, cooldown_s=2.0,
        has_opponent_list=True, has_native_incidents=False, has_damage=True,
        require_opponent_for_g_only=True,
    ),
    "AC Rally": SimCollisionProfile(
        sim_key="AC Rally", platform_default="PC",
        delta_v_threshold_kmh=26.0, peak_g_threshold=5.8, damage_delta_threshold=1.0,
        opponent_proximity_m=6.0, cooldown_s=2.5,
        has_opponent_list=False, has_native_incidents=False, has_damage=True,
        require_opponent_for_g_only=False,
    ),
    "LMU": SimCollisionProfile(
        sim_key="LMU", platform_default="PC",
        delta_v_threshold_kmh=16.0, peak_g_threshold=4.2, damage_delta_threshold=10.0,
        opponent_proximity_m=6.5, cooldown_s=2.0,
        has_opponent_list=True, has_native_incidents=False, has_damage=True,
        require_opponent_for_g_only=True,
    ),
    "iRacing": SimCollisionProfile(
        sim_key="iRacing", platform_default="PC",
        delta_v_threshold_kmh=16.0, peak_g_threshold=4.5, damage_delta_threshold=0.5,
        opponent_proximity_m=6.0, cooldown_s=2.0,
        has_opponent_list=True, has_native_incidents=True, has_damage=False,
        require_opponent_for_g_only=True,
    ),
    "AMS2": SimCollisionProfile(
        sim_key="AMS2", platform_default="PC",
        delta_v_threshold_kmh=18.0, peak_g_threshold=4.5, damage_delta_threshold=0.05,
        opponent_proximity_m=6.5, cooldown_s=2.0,
        has_opponent_list=True, has_native_incidents=False, has_damage=True,
        require_opponent_for_g_only=True,
    ),
    "RaceRoom": SimCollisionProfile(
        sim_key="RaceRoom", platform_default="PC",
        delta_v_threshold_kmh=18.0, peak_g_threshold=4.5, damage_delta_threshold=0.05,
        opponent_proximity_m=6.0, cooldown_s=2.0,
        has_opponent_list=False, has_native_incidents=False, has_damage=True,
        require_opponent_for_g_only=False,
    ),
    # --- Multiplataforma UDP (PC / Xbox / PS5) ---
    "F1": SimCollisionProfile(
        sim_key="F1", platform_default="PC/Xbox/PS5",
        delta_v_threshold_kmh=22.0, peak_g_threshold=5.5, damage_delta_threshold=0.5,
        opponent_proximity_m=6.5, cooldown_s=2.0,
        has_opponent_list=False, has_native_incidents=False, has_damage=True,
        require_opponent_for_g_only=False,
    ),
    "GT7": SimCollisionProfile(
        sim_key="GT7", platform_default="PS5",
        delta_v_threshold_kmh=22.0, peak_g_threshold=4.8, damage_delta_threshold=0.5,
        opponent_proximity_m=6.0, cooldown_s=2.5,
        has_opponent_list=False, has_native_incidents=False, has_damage=False,
        require_opponent_for_g_only=False,
    ),
    "Forza Motorsport": SimCollisionProfile(
        sim_key="Forza Motorsport", platform_default="PC/Xbox",
        delta_v_threshold_kmh=22.0, peak_g_threshold=4.8, damage_delta_threshold=0.5,
        opponent_proximity_m=6.0, cooldown_s=2.5,
        has_opponent_list=False, has_native_incidents=False, has_damage=False,
        require_opponent_for_g_only=False,
    ),
    "Forza Horizon": SimCollisionProfile(
        sim_key="Forza Horizon", platform_default="PC/Xbox",
        delta_v_threshold_kmh=28.0, peak_g_threshold=5.8, damage_delta_threshold=0.5,
        opponent_proximity_m=6.0, cooldown_s=2.5,
        has_opponent_list=False, has_native_incidents=False, has_damage=False,
        require_opponent_for_g_only=False,
    ),
    "DiRT Rally": SimCollisionProfile(
        sim_key="DiRT Rally", platform_default="PC/Xbox/PS5",
        delta_v_threshold_kmh=28.0, peak_g_threshold=6.2, damage_delta_threshold=0.5,
        opponent_proximity_m=6.0, cooldown_s=3.0,
        has_opponent_list=False, has_native_incidents=False, has_damage=False,
        require_opponent_for_g_only=False,
    ),
}

DEFAULT_PROFILE = SimCollisionProfile(
    sim_key="UNKNOWN", platform_default="PC",
    delta_v_threshold_kmh=22.0, peak_g_threshold=5.0, damage_delta_threshold=0.5,
    opponent_proximity_m=6.0, cooldown_s=2.5,
    has_opponent_list=False, has_native_incidents=False, has_damage=False,
    require_opponent_for_g_only=False,
)


def resolve_sim_profile(sim_name: str, overrides: Optional[Dict[str, Dict[str, Any]]] = None) -> SimCollisionProfile:
    """Resolve o perfil calibrado para qualquer variante de nome de simulador."""
    raw = (sim_name or "").strip()
    low = raw.lower()
    base = DEFAULT_PROFILE
    if raw in SIM_PROFILES:
        base = SIM_PROFILES[raw]
    elif low.startswith("f1"):
        base = SIM_PROFILES["F1"]
    elif "horizon" in low or low in ("fh5", "fh6"):
        base = SIM_PROFILES["Forza Horizon"]
    elif "forza" in low:
        base = SIM_PROFILES["Forza Motorsport"]
    elif "dirt" in low or "wrc" in low:
        base = SIM_PROFILES["DiRT Rally"]
    elif "gt7" in low or "gran turismo" in low:
        base = SIM_PROFILES["GT7"]
    elif "lmu" in low or "le mans" in low or "rfactor" in low:
        base = SIM_PROFILES["LMU"]
    elif "iracing" in low:
        base = SIM_PROFILES["iRacing"]
    elif "ams2" in low or "automobilista" in low:
        base = SIM_PROFILES["AMS2"]
    elif "raceroom" in low or "r3e" in low:
        base = SIM_PROFILES["RaceRoom"]
    elif "ac evo" in low:
        base = SIM_PROFILES["AC EVO"]
    elif "ac rally" in low:
        base = SIM_PROFILES["AC Rally"]
    elif "acc" in low or "competizione" in low:
        base = SIM_PROFILES["ACC"]
    elif low == "ac" or "assetto" in low:
        base = SIM_PROFILES["AC"]

    if overrides and base.sim_key in overrides:
        ov = overrides[base.sim_key]
        data = asdict(base)
        for k, v in ov.items():
            if k in data:
                data[k] = v
        return SimCollisionProfile(**data)
    return base


@dataclass
class TournamentCollisionConfig:
    enabled: bool = True
    debug: bool = False
    api_base_url: str = "https://bestlaps.pro"
    endpoint_path: str = "/api/tournaments/events/collision"
    queue_max_size: int = 512
    http_timeout_s: float = 4.0
    max_retries: int = 3
    spool_file: Optional[str] = None
    profile_overrides: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def from_env(cls, config_path: Optional[str] = None) -> "TournamentCollisionConfig":
        cfg = cls()
        if config_path and os.path.isfile(config_path):
            try:
                with open(config_path, "r", encoding="utf-8") as fh:
                    raw = json.load(fh)
                if isinstance(raw, dict):
                    cfg.enabled = bool(raw.get("enabled", cfg.enabled))
                    cfg.debug = bool(raw.get("debug", cfg.debug))
                    cfg.api_base_url = str(raw.get("api_base_url", cfg.api_base_url)).rstrip("/")
                    cfg.endpoint_path = str(raw.get("endpoint_path", cfg.endpoint_path))
                    cfg.queue_max_size = int(raw.get("queue_max_size", cfg.queue_max_size))
                    cfg.http_timeout_s = float(raw.get("http_timeout_s", cfg.http_timeout_s))
                    cfg.max_retries = int(raw.get("max_retries", cfg.max_retries))
                    if isinstance(raw.get("profile_overrides"), dict):
                        cfg.profile_overrides = raw["profile_overrides"]
            except Exception as exc:
                logger.warning("[TOURNAMENT] Falha ao ler config JSON %s: %s", config_path, exc)

        env_en = os.environ.get("BESTLAPS_TOURNAMENT_COLLISION_ENABLED")
        if env_en is not None:
            cfg.enabled = env_en.strip().lower() not in ("0", "false", "no", "off")
        env_dbg = os.environ.get("BESTLAPS_TOURNAMENT_DEBUG")
        if env_dbg is not None:
            cfg.debug = env_dbg.strip().lower() in ("1", "true", "yes", "on")
        env_url = os.environ.get("BESTLAPS_API_URL")
        if env_url:
            cfg.api_base_url = env_url.strip().rstrip("/")
        return cfg


# ==============================================================================
# 2. CONTRATO UNIVERSAL DE TELEMETRIA E EVENTO DE COLISÃO
# ==============================================================================

@dataclass
class TournamentTelemetrySnapshot:
    sim: str
    platform: str
    track: str
    car: str
    lap: int
    sim_time_ms: int
    session_type: int  # 0=Practice, 1=Qualify, 2=Race, -1=Unknown
    is_live: bool
    is_in_pit: bool
    is_valid_lap: bool
    speed_kmh: float
    g_lat: float = 0.0
    g_lon: float = 0.0
    g_vert: float = 0.0
    damage_total: Optional[float] = None
    native_incident_count: Optional[int] = None
    native_collision_flag: bool = False
    nearest_opponent_id: Optional[str] = None
    nearest_opponent_distance_m: Optional[float] = None
    user_id: Optional[str] = None
    session_id: str = ""
    tournament_id: Optional[str] = None

    @property
    def g_total(self) -> float:
        return math.hypot(self.g_lat, self.g_lon)


@dataclass
class CollisionEvent:
    event_id: str
    event_type: str  # "car_to_car_collision"
    user_id: Optional[str]
    tournament_id: Optional[str]
    session_id: str
    sim: str
    platform: str
    track: str
    car: str
    lap: int
    sim_time_ms: int
    speed_before_kmh: float
    speed_after_kmh: float
    delta_v_kmh: float
    peak_g: float
    native_incident_delta: int
    damage_delta: float
    nearest_opponent_id: Optional[str]
    nearest_opponent_distance_m: Optional[float]
    source_signals: List[str]
    collector_version: str = COLLECTOR_VERSION
    timestamp_utc: str = ""

    def to_payload(self) -> Dict[str, Any]:
        return asdict(self)


def _extract_nearest_opponent_from_acc_graphics(graphics: Any) -> Tuple[Optional[str], Optional[float]]:
    """
    Calcula a distância euclidiana ao oponente mais próximo a partir de
    SPageFileGraphic.carCoordinates (ACC / AC / AC EVO).
    O carro do jogador está no índice playerCarID (ou 0 por padrão).
    """
    try:
        active = int(getattr(graphics, "activeCars", 0) or 0)
        if active <= 1:
            return None, None
        coords = getattr(graphics, "carCoordinates", None)
        if coords is None:
            return None, None
        player_id = int(getattr(graphics, "playerCarID", 0) or 0)
        car_ids = getattr(graphics, "carID", None)

        # Localiza índice do jogador
        player_idx = 0
        if car_ids is not None:
            for idx in range(min(active, 60)):
                if int(car_ids[idx]) == player_id:
                    player_idx = idx
                    break

        px, py, pz = float(coords[player_idx][0]), float(coords[player_idx][1]), float(coords[player_idx][2])
        if px == 0.0 and py == 0.0 and pz == 0.0:
            return None, None

        min_dist = float("inf")
        nearest_id: Optional[str] = None
        for idx in range(min(active, 60)):
            if idx == player_idx:
                continue
            ox, oy, oz = float(coords[idx][0]), float(coords[idx][1]), float(coords[idx][2])
            if ox == 0.0 and oy == 0.0 and oz == 0.0:
                continue
            dist = math.sqrt((px - ox) ** 2 + (py - oy) ** 2 + (pz - oz) ** 2)
            if dist < min_dist:
                min_dist = dist
                opp_cid = int(car_ids[idx]) if car_ids is not None else idx
                nearest_id = f"car_{opp_cid}"

        if math.isfinite(min_dist):
            return nearest_id, round(min_dist, 2)
    except Exception:
        pass
    return None, None


def normalize_acc_snapshot(
    snap: Any,
    *,
    sim_name: str,
    user_id: Optional[str] = None,
    session_id: str = "",
    tournament_id: Optional[str] = None,
    platform: Optional[str] = None,
) -> TournamentTelemetrySnapshot:
    """
    Adaptador universal: converte qualquer ACCSnapshot (produzido por qualquer
    um dos 10 leitores / 14+ jogos do coletor) em TournamentTelemetrySnapshot.
    """
    p = snap.physics
    g = snap.graphics
    s = snap.static
    profile = resolve_sim_profile(sim_name)

    try:
        dmg_arr = getattr(p, "carDamage", None)
        dmg_total: Optional[float] = (
            round(sum(float(dmg_arr[i]) for i in range(5)), 4) if dmg_arr is not None else None
        )
    except Exception:
        dmg_total = None

    try:
        g_lat = float(p.accG[0])
        g_vert = float(p.accG[1])
        g_lon = float(p.accG[2])
    except Exception:
        g_lat, g_vert, g_lon = 0.0, 0.0, 0.0

    # Proximidade de oponente: usa campo direto do leitor (LMU, iRacing, AMS2)
    # ou calcula via graphics.carCoordinates (ACC, AC, AC EVO).
    opp_id = getattr(snap, "nearest_opponent_id", None)
    opp_dist = getattr(snap, "nearest_opponent_distance_m", None)
    if opp_dist is None:
        opp_id, opp_dist = _extract_nearest_opponent_from_acc_graphics(g)

    return TournamentTelemetrySnapshot(
        sim=sim_name or "UNKNOWN",
        platform=platform or profile.platform_default,
        track=str(getattr(s, "track", "") or "").strip(),
        car=str(getattr(s, "carModel", "") or "").strip(),
        lap=int(getattr(g, "completedLaps", 0) or 0),
        sim_time_ms=int(getattr(g, "iCurrentTime", 0) or 0),
        session_type=int(getattr(g, "session", -1)),
        is_live=(int(getattr(g, "status", 0) or 0) == 2),
        is_in_pit=bool(int(getattr(g, "isInPit", 0) or 0)),
        is_valid_lap=bool(int(getattr(g, "isValidLap", 1))),
        speed_kmh=float(getattr(p, "speedKmh", 0.0) or 0.0),
        g_lat=g_lat,
        g_lon=g_lon,
        g_vert=g_vert,
        damage_total=dmg_total,
        native_incident_count=getattr(snap, "native_incident_count", None),
        native_collision_flag=bool(getattr(snap, "native_collision_flag", False)),
        nearest_opponent_id=opp_id,
        nearest_opponent_distance_m=opp_dist,
        user_id=user_id,
        session_id=session_id,
        tournament_id=tournament_id,
    )


def generate_deterministic_event_id(
    *,
    user_id: Optional[str],
    session_id: str,
    sim: str,
    lap: int,
    sim_time_ms: int,
    opponent_id: Optional[str],
    bucket_ms: int = 2000,
) -> str:
    """
    Gera um event_id determinístico para garantir idempotência no backend.
    Mesmo que um pacote seja reprocessado dentro da mesma janela (bucket_ms),
    o event_id resultante é idêntico.
    """
    bucket = int(max(0, sim_time_ms) // max(500, bucket_ms))
    raw_key = f"{user_id or 'anon'}|{session_id or 'nosess'}|{sim}|{lap}|{bucket}|{opponent_id or 'unknown'}"
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:32]
    # Formata como UUID v5-like para compatibilidade com colunas UUID ou TEXT
    return f"{digest[:8]}-{digest[8:12]}-{digest[12:16]}-{digest[16:20]}-{digest[20:32]}"


# ==============================================================================
# 3. MOTOR DE DETECÇÃO DE COLISÕES CARRO-A-CARRO
# ==============================================================================

class TournamentCollisionDetector:
    """
    Analisa snapshots normalizados em O(1) por tick (sem I/O, sem locks pesados)
    e emite CollisionEvent quando uma colisão carro-a-carro ou impacto penalizável
    é confirmado pelos sinais combinados do simulador.
    """

    def __init__(self, config: Optional[TournamentCollisionConfig] = None) -> None:
        self.config = config or TournamentCollisionConfig()
        self._speed_window: Deque[Tuple[float, float]] = deque(maxlen=40)  # (ts_s, speed_kmh)
        self._last_damage: Optional[float] = None
        self._last_native_incidents: Optional[int] = None
        self._last_sim_key: str = ""
        self._last_event_sim_ms: int = -999999
        self._last_event_mono: float = 0.0
        self._lap_collisions: List[CollisionEvent] = []
        self._session_collisions_count: int = 0
        self._tracked_lap: int = -1

    def reset_session(self) -> None:
        self._speed_window.clear()
        self._last_damage = None
        self._last_native_incidents = None
        self._last_event_sim_ms = -999999
        self._last_event_mono = 0.0
        self._lap_collisions.clear()
        self._session_collisions_count = 0
        self._tracked_lap = -1

    def reset_lap(self) -> None:
        self._lap_collisions.clear()

    def _log_debug(self, msg: str, *args: Any) -> None:
        if self.config.debug:
            logger.info("[TOURNAMENT-COLLISION] " + msg, *args)

    def _in_cooldown(self, sim_time_ms: int, now_mono: float, cooldown_s: float) -> bool:
        cooldown_ms = int(cooldown_s * 1000.0)
        # Se sim_time_ms avançou normalmente, usa tempo da simulação; caso contrário, monotônico
        if sim_time_ms > 0 and self._last_event_sim_ms > 0 and sim_time_ms >= self._last_event_sim_ms:
            if (sim_time_ms - self._last_event_sim_ms) < cooldown_ms:
                return True
        if self._last_event_mono > 0.0 and (now_mono - self._last_event_mono) < cooldown_s:
            return True
        return False

    def update(self, snap: TournamentTelemetrySnapshot, now_mono: Optional[float] = None) -> Optional[CollisionEvent]:
        if not self.config.enabled:
            return None

        now = time.monotonic() if now_mono is None else float(now_mono)
        profile = resolve_sim_profile(snap.sim, self.config.profile_overrides)

        # Troca de simulador -> reseta estado interno
        if profile.sim_key != self._last_sim_key:
            self.reset_session()
            self._last_sim_key = profile.sim_key
            self._log_debug("Simulador ativo: %s (%s)", profile.sim_key, snap.platform)

        if snap.lap != self._tracked_lap:
            self._tracked_lap = snap.lap
            self.reset_lap()

        # Atualiza janela de velocidade (~150ms) para calcular delta_v real
        self._speed_window.append((now, snap.speed_kmh))
        speed_before = snap.speed_kmh
        for ts_old, spd_old in self._speed_window:
            if (now - ts_old) <= 0.25 and spd_old > speed_before:
                speed_before = spd_old
        delta_v = max(0.0, speed_before - snap.speed_kmh)

        # Calcula delta de dano
        damage_delta = 0.0
        if snap.damage_total is not None:
            if self._last_damage is not None and snap.damage_total > self._last_damage:
                damage_delta = round(snap.damage_total - self._last_damage, 4)
            self._last_damage = snap.damage_total

        # Calcula delta de incidentes nativos (ex: iRacing 0x/1x/2x/4x)
        native_inc_delta = 0
        if snap.native_incident_count is not None:
            if self._last_native_incidents is not None and snap.native_incident_count > self._last_native_incidents:
                native_inc_delta = int(snap.native_incident_count - self._last_native_incidents)
            self._last_native_incidents = snap.native_incident_count

        # Filtros de estado elegível (não punir menu, pausa ou boxes)
        if not snap.is_live:
            self._log_debug("Ignorado (%s): sessão não está ao vivo", profile.sim_key)
            return None
        if snap.is_in_pit:
            self._log_debug("Ignorado (%s): carro nos boxes", profile.sim_key)
            return None

        peak_g = round(snap.g_total, 2)
        opp_dist = snap.nearest_opponent_distance_m
        opponent_nearby = (opp_dist is not None) and (opp_dist <= profile.opponent_proximity_m)

        # Avaliação multi-sinal
        source_signals: List[str] = []
        triggered = False

        # Sinal A: Incidente nativo 4x (iRacing car contact)
        if native_inc_delta >= 4:
            source_signals.append("native_incident_4x")
            triggered = True

        # Sinal B: Flag nativa explícita de colisão
        if snap.native_collision_flag:
            source_signals.append("native_collision_flag")
            triggered = True

        # Sinal C: Aumento súbito de dano
        if damage_delta >= profile.damage_delta_threshold:
            source_signals.append("damage_delta")
            if opponent_nearby:
                source_signals.append("opponent_proximity")
                triggered = True
            elif not profile.has_opponent_list or delta_v >= (profile.delta_v_threshold_kmh * 0.65) or peak_g >= (profile.peak_g_threshold * 0.8):
                triggered = True

        # Sinal D: Impacto físico (delta_v + peak_g)
        if delta_v >= profile.delta_v_threshold_kmh:
            source_signals.append("delta_v")
        if peak_g >= profile.peak_g_threshold:
            source_signals.append("peak_g")
        if opponent_nearby and "opponent_proximity" not in source_signals:
            source_signals.append("opponent_proximity")

        if not triggered:
            if profile.require_opponent_for_g_only:
                # Simuladores com lista de oponentes: exige proximidade para impacto físico puro
                if opponent_nearby and (delta_v >= profile.delta_v_threshold_kmh or peak_g >= profile.peak_g_threshold):
                    triggered = True
            else:
                # Console/UDP sem lista de oponentes: exige AMBOS delta_v E peak_g (evita falso positivo em frenagem/zebra)
                if delta_v >= profile.delta_v_threshold_kmh and peak_g >= profile.peak_g_threshold and speed_before >= 30.0:
                    triggered = True

        if not triggered:
            if delta_v >= profile.delta_v_threshold_kmh * 0.7 or peak_g >= profile.peak_g_threshold * 0.8:
                self._log_debug(
                    "Filtrado (%s): delta_v=%.1f peak_g=%.2f dmg=%.3f opp_dist=%s (sinais=%s)",
                    profile.sim_key, delta_v, peak_g, damage_delta, opp_dist, source_signals,
                )
            return None

        # Cooldown anti-duplicidade
        if self._in_cooldown(snap.sim_time_ms, now, profile.cooldown_s):
            self._log_debug("Filtrado (%s): dentro da janela de cooldown (%.1fs)", profile.sim_key, profile.cooldown_s)
            return None

        self._last_event_sim_ms = snap.sim_time_ms
        self._last_event_mono = now

        event_id = generate_deterministic_event_id(
            user_id=snap.user_id,
            session_id=snap.session_id,
            sim=profile.sim_key,
            lap=snap.lap,
            sim_time_ms=snap.sim_time_ms,
            opponent_id=snap.nearest_opponent_id,
            bucket_ms=int(profile.cooldown_s * 1000.0),
        )

        event = CollisionEvent(
            event_id=event_id,
            event_type="car_to_car_collision",
            user_id=snap.user_id,
            tournament_id=snap.tournament_id,
            session_id=snap.session_id,
            sim=profile.sim_key,
            platform=snap.platform,
            track=snap.track,
            car=snap.car,
            lap=snap.lap,
            sim_time_ms=snap.sim_time_ms,
            speed_before_kmh=round(speed_before, 1),
            speed_after_kmh=round(snap.speed_kmh, 1),
            delta_v_kmh=round(delta_v, 1),
            peak_g=peak_g,
            native_incident_delta=native_inc_delta,
            damage_delta=damage_delta,
            nearest_opponent_id=snap.nearest_opponent_id,
            nearest_opponent_distance_m=opp_dist,
            source_signals=source_signals,
            collector_version=COLLECTOR_VERSION,
            timestamp_utc=datetime.now(timezone.utc).isoformat(),
        )

        self._lap_collisions.append(event)
        self._session_collisions_count += 1
        self._log_debug(
            "EVENTO DISPARADO (%s): id=%s delta_v=%.1f peak_g=%.2f dmg=%.3f inc=%d opp=%s(%sm) sinais=%s",
            profile.sim_key, event.event_id, delta_v, peak_g, damage_delta,
            native_inc_delta, event.nearest_opponent_id, opp_dist, source_signals,
        )
        return event

    def get_lap_integrity_summary(self) -> Dict[str, Any]:
        """Retorna metadados de corrida limpa da volta atual para o torneio."""
        count = len(self._lap_collisions)
        return {
            "clean_lap_no_collision": count == 0,
            "car_to_car_collisions": count,
            "session_collisions_total": self._session_collisions_count,
            "collision_event_ids": [e.event_id for e in self._lap_collisions],
        }
