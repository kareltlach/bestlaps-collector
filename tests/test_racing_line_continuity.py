import math
import os
import sys
import unittest

COLLECTOR_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if COLLECTOR_DIR not in sys.path:
    sys.path.insert(0, COLLECTOR_DIR)

from acc_reader import ACCSnapshot  # noqa: E402
from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic  # noqa: E402
from lap_recorder import LapRecorder  # noqa: E402


def _make_circle_snap(
    angle_rad: float,
    radius_m: float,
    *,
    lap: int,
    norm_pos: float,
    time_ms: int,
    last_time_ms: int = 0,
    packet_id: int = 1,
    zero_coord: bool = False,
    nan_coord: bool = False,
    sim: str = "LMU",
) -> ACCSnapshot:
    p = SPageFilePhysics()
    g = SPageFileGraphic()
    s = SPageFileStatic()

    p.packetId = packet_id
    p.speedKmh = 180.0
    p.gas = 0.9
    p.brake = 0.0
    p.gear = 5
    p.rpms = 7500
    p.fuel = 40.0

    g.packetId = packet_id
    g.status = 2  # AC_LIVE
    g.session = 0
    g.isInPit = 0
    g.completedLaps = lap
    g.normalizedCarPosition = norm_pos
    g.iCurrentTime = time_ms
    g.iLastTime = last_time_ms
    g.isValidLap = 1
    g.playerCarID = 0

    if nan_coord:
        x, y, z = float("nan"), 0.0, float("nan")
    elif zero_coord:
        x, y, z = 0.0, 0.0, 0.0
    else:
        x = radius_m * math.cos(angle_rad)
        y = 12.5  # altitude (Y) não deve se misturar ao plano horizontal (X, Z)
        z = radius_m * math.sin(angle_rad)

    g.carCoordinates[0][0] = x
    g.carCoordinates[0][1] = y
    g.carCoordinates[0][2] = z

    s.smVersion = sim
    s.track = "Interlagos"
    s.carModel = "Ferrari 499P"
    s.trackSPlineLength = float(2.0 * math.pi * radius_m)
    return ACCSnapshot(physics=p, graphics=g, static=s)


class TestRacingLineContinuity(unittest.TestCase):
    def test_full_lap_continuity_and_zero_coord_filtering(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            rec = LapRecorder(laps_dir=Path(tmpdir))
            radius = 400.0
            n_steps = 120
            saved_lap = None

            # Volta completa (lap 0 -> lap 1) com 2 frames corrompidos (0,0,0) e NaN no meio
            for i in range(n_steps):
                frac = i / float(n_steps)
                angle = frac * 2.0 * math.pi
                snap = _make_circle_snap(
                    angle,
                    radius,
                    lap=0,
                    norm_pos=frac,
                    time_ms=int(frac * 90000),
                    packet_id=i + 1,
                    zero_coord=(i == 45),
                    nan_coord=(i == 75),
                )
                out = rec.process_snapshot(snap)
                if out.get("completedLap") is not None:
                    saved_lap = out["completedLap"]

            # Cruzamento da linha de chegada (lap 1, norm_pos 0.002)
            cross_snap = _make_circle_snap(
                0.002 * 2.0 * math.pi,
                radius,
                lap=1,
                norm_pos=0.002,
                time_ms=180,
                last_time_ms=90000,
                packet_id=n_steps + 1,
            )
            out = rec.process_snapshot(cross_snap)
            if out.get("completedLap") is not None:
                saved_lap = out["completedLap"]

            # Volta salva no disco em tmpdir
            import json
            saved_files = [f for f in os.listdir(tmpdir) if f.endswith(".json")]
            self.assertGreaterEqual(len(saved_files), 1, "A volta completa deveria ter sido salva em disco")
            with open(os.path.join(tmpdir, saved_files[0]), "r", encoding="utf-8") as fh:
                saved_lap = json.load(fh)
            pts = saved_lap["points"]
            self.assertGreaterEqual(len(pts), 100)

            # Nenhum ponto (0,0) ou NaN salvo
            for pt in pts:
                self.assertTrue(math.isfinite(pt["x"]) and math.isfinite(pt["z"]))
                self.assertFalse(abs(pt["x"]) < 1e-3 and abs(pt["z"]) < 1e-3)

            # Continuidade espacial: distância máxima entre pontos consecutivos e no fechamento do loop
            max_step = 0.0
            for i in range(len(pts) - 1):
                d = math.hypot(pts[i + 1]["x"] - pts[i]["x"], pts[i + 1]["z"] - pts[i]["z"])
                if d > max_step:
                    max_step = d
            close_gap = math.hypot(pts[-1]["x"] - pts[0]["x"], pts[-1]["z"] - pts[0]["z"])
            self.assertLess(max_step, 60.0)
            self.assertLess(close_gap, 40.0)

    def test_unified_bounding_box_preserves_ref_vs_cmp_offset(self):
        # Duas voltas na mesma pista com 20cm (0.2m) de diferença na tangência
        ref_x = [0.0, 100.0, 200.0]
        ref_z = [0.0, 10.0, 0.0]
        cmp_x = [0.0, 100.0, 200.0]
        cmp_z = [0.0, 10.2, 0.0]  # 20 cm mais aberto no ápice

        min_x = min(ref_x + cmp_x)
        max_x = max(ref_x + cmp_x)
        min_z = min(ref_z + cmp_z)
        max_z = max(ref_z + cmp_z)

        # Mesma escala para REF e CMP preserva exatamente a razão de 0.2m
        scale = 1000.0 / max(max_x - min_x, max_z - min_z)
        ref_apex_px = (ref_z[1] - min_z) * scale
        cmp_apex_px = (cmp_z[1] - min_z) * scale
        self.assertAlmostEqual(cmp_apex_px - ref_apex_px, 0.2 * scale, places=5)


if __name__ == "__main__":
    unittest.main()
