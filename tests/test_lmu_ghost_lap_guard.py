"""Tests for ghost-lap / micro-lap (0:00.020) protection in LMU and all simulators."""
import sys
import tempfile
import unittest
from pathlib import Path

COLLECTOR_DIR = Path(__file__).resolve().parent.parent
if str(COLLECTOR_DIR) not in sys.path:
    sys.path.insert(0, str(COLLECTOR_DIR))

from acc_reader import ACCSnapshot
from acc_structs import SPageFileGraphic, SPageFilePhysics, SPageFileStatic
from lap_recorder import LapRecorder, MIN_MOVING_SAMPLES, MIN_VALID_LAP_MS


def _make_snapshot(
    *,
    game: str = "LMU",
    track: str = "Le Mans",
    car: str = "Ferrari 499P",
    track_len: float = 5000.0,
    completed_laps: int = 0,
    norm_pos: float = 0.01,
    cur_time_ms: int = 0,
    last_time_ms: int = 0,
    speed_kmh: float = 180.0,
    in_pit: int = 0,
    is_valid: int = 1,
    x: float = 0.0,
    z: float = 0.0,
) -> ACCSnapshot:
    p = SPageFilePhysics()
    p.speedKmh = float(speed_kmh)
    p.rpms = 6500
    p.gear = 4
    p.gas = 0.8
    p.brake = 0.0
    p.airTemp = 22.0
    p.roadTemp = 30.0
    p.fuel = 40.0

    g = SPageFileGraphic()
    g.status = 2  # AC_LIVE
    g.session = 2  # Race
    g.isInPit = int(in_pit)
    g.completedLaps = int(completed_laps)
    g.normalizedCarPosition = float(norm_pos)
    g.iCurrentTime = int(cur_time_ms)
    g.iLastTime = int(last_time_ms)
    g.isValidLap = int(is_valid)
    g.carCoordinates[0][0] = float(x)
    g.carCoordinates[0][1] = 0.0
    g.carCoordinates[0][2] = float(z)

    s = SPageFileStatic()
    s.smVersion = game
    s.track = track
    s.carModel = car
    s.trackSPlineLength = float(track_len)

    return ACCSnapshot(physics=p, graphics=g, static=s)


class TestLmuGhostLapGuard(unittest.TestCase):
    def test_lmu_session_reset_20ms_ghost_lap_is_rejected(self):
        """Simulates LMU Return to Garage / session restart incrementing completedLaps at 20ms with mLastLapTime <= 0."""
        with tempfile.TemporaryDirectory() as tmp:
            rec = LapRecorder(laps_dir=Path(tmp))

            # Tick 1: car spawns near S/F at 0ms
            r1 = rec.process_snapshot(
                _make_snapshot(completed_laps=0, norm_pos=0.001, cur_time_ms=0, last_time_ms=0, speed_kmh=0.0)
            )
            self.assertIsNone(r1["completed_lap"])

            # Tick 2: 20ms later, LMU increments mTotalLaps during Return to Garage / restart with mLastLapTime <= 0
            r2 = rec.process_snapshot(
                _make_snapshot(
                    completed_laps=1,
                    norm_pos=0.002,
                    cur_time_ms=20,
                    last_time_ms=0,
                    speed_kmh=0.0,
                    is_valid=0,
                )
            )
            self.assertIsNone(r2["completed_lap"])
            # Ensure zero .json / .blap.gz files were written
            self.assertEqual(list(Path(tmp).glob("*")), [])

    def test_direct_micro_lap_below_15s_or_50_moving_samples_rejected(self):
        """Universal guard in _build_and_save_lap rejects any lap < 15.0s or < 50 moving samples."""
        with tempfile.TemporaryDirectory() as tmp:
            rec = LapRecorder(laps_dir=Path(tmp))
            rec._points = [
                {"timeMs": i * 2, "dist": i * 1.0, "speed": 100.0, "x": float(i), "z": 0.0, "gas": 50.0, "brake": 0.0, "steer": 0.0}
                for i in range(10)
            ]
            snap = _make_snapshot(completed_laps=1, norm_pos=0.01, cur_time_ms=20, last_time_ms=0)
            saved = rec._build_and_save_lap(snap, force_time_ms=20)
            self.assertIsNone(saved)
            self.assertEqual(list(Path(tmp).glob("*")), [])

    def test_real_lmu_lap_is_recorded_normally(self):
        """Zero regression: a real 92.5s LMU lap crossing S/F with >= 50 moving samples IS saved."""
        with tempfile.TemporaryDirectory() as tmp:
            rec = LapRecorder(laps_dir=Path(tmp))
            total_samples = max(MIN_MOVING_SAMPLES + 30, 80)
            lap_ms = 92_500

            for i in range(total_samples):
                frac = i / float(total_samples)
                t_ms = int(frac * lap_ms)
                snap = _make_snapshot(
                    completed_laps=0,
                    norm_pos=frac * 0.99,
                    cur_time_ms=t_ms,
                    last_time_ms=0,
                    speed_kmh=210.0,
                    x=frac * 5000.0,
                    z=10.0,
                )
                res = rec.process_snapshot(snap)
                self.assertIsNone(res["completed_lap"])

            # Cross Start/Finish line -> completedLaps increments to 1, norm_pos wraps to 0.005
            finish_snap = _make_snapshot(
                completed_laps=1,
                norm_pos=0.005,
                cur_time_ms=50,
                last_time_ms=lap_ms,
                speed_kmh=220.0,
                x=5000.0,
                z=10.0,
            )
            res_finish = rec.process_snapshot(finish_snap)
            self.assertIsNotNone(res_finish["completed_lap"])
            self.assertGreaterEqual(res_finish["completed_lap"]["lapTimeMs"], MIN_VALID_LAP_MS)
            self.assertEqual(res_finish["completed_lap"]["lapTimeMs"], lap_ms)


if __name__ == "__main__":
    unittest.main()
