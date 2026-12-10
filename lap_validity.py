"""
BESTLAPS Universal Lap Validity & XP Eligibility Contract (v2.15.0)

Padroniza a validação de volta válida/inválida (is_valid, off_track, track_cut,
penalidades, colisões) para TODOS os 14+ simuladores (PC, Xbox e PS5) e aplica
a regra obrigatória de elegibilidade de XP:
  - XP de volta válida SÓ é elegível quando is_valid == True e sem motivos de invalidação.
  - Uma vez invalidada no meio da volta N, o estado persiste até o fim da volta N.
  - Na transição para a volta N+1, o estado reseta de forma limpa sem contaminação.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class LapValidityState:
    is_valid: bool = True
    invalidation_reasons: List[str] = field(default_factory=list)
    off_track_detected: bool = False
    first_invalid_at_sim_time_ms: Optional[int] = None
    first_invalid_lap_dist_pct: Optional[float] = None
    source_signals: List[str] = field(default_factory=list)

    @property
    def xp_eligible(self) -> bool:
        return bool(self.is_valid) and len(self.invalidation_reasons) == 0

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["xp_eligible"] = self.xp_eligible
        return d


class LapValidityTracker:
    """Rastreia e persiste a validade de uma volta do início ao cruzamento S/F."""

    def __init__(self) -> None:
        self._tracked_lap: int = -1
        self._state = LapValidityState()

    def reset_lap(self, lap_num: int = -1) -> None:
        self._tracked_lap = lap_num
        self._state = LapValidityState()

    @property
    def state(self) -> LapValidityState:
        return self._state

    def mark_invalid(
        self,
        reason: str,
        *,
        source_signal: str,
        sim_time_ms: int = 0,
        lap_dist_pct: float = 0.0,
        is_off_track: bool = False,
    ) -> None:
        if self._state.is_valid:
            self._state.is_valid = False
            self._state.first_invalid_at_sim_time_ms = int(max(0, sim_time_ms))
            self._state.first_invalid_lap_dist_pct = round(float(max(0.0, min(1.0, lap_dist_pct))), 4)
        if reason and reason not in self._state.invalidation_reasons:
            self._state.invalidation_reasons.append(reason)
        if source_signal and source_signal not in self._state.source_signals:
            self._state.source_signals.append(source_signal)
        if is_off_track:
            self._state.off_track_detected = True

    def update(
        self,
        *,
        lap_num: int,
        sim_is_valid_lap: bool,
        sim_time_ms: int,
        lap_dist_pct: float,
        tyres_out: int = 0,
        native_off_track: bool = False,
        native_track_cut: bool = False,
        native_penalty: bool = False,
        collision_invalidated: bool = False,
        source_hint: str = "sim_native",
    ) -> LapValidityState:
        # Transição limpa para nova volta N+1: reseta sem contaminar
        if lap_num != self._tracked_lap:
            self.reset_lap(lap_num)

        if not sim_is_valid_lap:
            self.mark_invalid(
                "SIM_INVALID_LAP",
                source_signal=f"{source_hint}:isValidLap=0",
                sim_time_ms=sim_time_ms,
                lap_dist_pct=lap_dist_pct,
            )

        if native_off_track or tyres_out >= 4:
            self.mark_invalid(
                "OFF_TRACK",
                source_signal=f"{source_hint}:off_track_4wheels" if tyres_out >= 4 else f"{source_hint}:off_track",
                sim_time_ms=sim_time_ms,
                lap_dist_pct=lap_dist_pct,
                is_off_track=True,
            )

        if native_track_cut:
            self.mark_invalid(
                "TRACK_CUT",
                source_signal=f"{source_hint}:track_cut",
                sim_time_ms=sim_time_ms,
                lap_dist_pct=lap_dist_pct,
                is_off_track=True,
            )

        if native_penalty:
            self.mark_invalid(
                "PENALTY",
                source_signal=f"{source_hint}:penalty",
                sim_time_ms=sim_time_ms,
                lap_dist_pct=lap_dist_pct,
            )

        if collision_invalidated:
            self.mark_invalid(
                "COLLISION_INVALIDATION",
                source_signal="tournament_collision",
                sim_time_ms=sim_time_ms,
                lap_dist_pct=lap_dist_pct,
            )

        return self._state


def evaluate_lap_xp_reward(is_valid: bool, base_xp: int, invalidation_reasons: Optional[List[str]] = None) -> int:
    """Regra obrigatória de XP: volta inválida SEMPRE recebe 0 XP."""
    if not is_valid:
        return 0
    if invalidation_reasons and len(invalidation_reasons) > 0:
        return 0
    return max(0, int(base_xp))
