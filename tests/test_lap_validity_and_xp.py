import os
import sys
import unittest

COLLECTOR_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if COLLECTOR_DIR not in sys.path:
    sys.path.insert(0, COLLECTOR_DIR)

from lap_validity import LapValidityTracker, evaluate_lap_xp_reward  # noqa: E402


class TestLapValidityAndXp(unittest.TestCase):
    def test_lmu_off_track_4_wheels_marks_lap_invalid_and_blocks_xp(self):
        tracker = LapValidityTracker()
        # Início da volta 1 limpo
        st = tracker.update(
            lap_num=1, sim_is_valid_lap=True, sim_time_ms=5000, lap_dist_pct=0.10, tyres_out=0, source_hint="LMU"
        )
        self.assertTrue(st.is_valid)
        self.assertTrue(st.xp_eligible)
        self.assertEqual(evaluate_lap_xp_reward(st.is_valid, 100, st.invalidation_reasons), 100)

        # Piloto sai da pista com as 4 rodas na grama/brita no LMU
        st = tracker.update(
            lap_num=1, sim_is_valid_lap=True, sim_time_ms=22500, lap_dist_pct=0.42, tyres_out=4, source_hint="LMU"
        )
        self.assertFalse(st.is_valid)
        self.assertTrue(st.off_track_detected)
        self.assertIn("OFF_TRACK", st.invalidation_reasons)
        self.assertEqual(st.first_invalid_at_sim_time_ms, 22500)
        self.assertFalse(st.xp_eligible)
        self.assertEqual(evaluate_lap_xp_reward(st.is_valid, 100, st.invalidation_reasons), 0)

        # Volta para o asfalto na mesma volta 1 -> invalidação PERSISTE até cruzar S/F
        st = tracker.update(
            lap_num=1, sim_is_valid_lap=True, sim_time_ms=45000, lap_dist_pct=0.80, tyres_out=0, source_hint="LMU"
        )
        self.assertFalse(st.is_valid)
        self.assertFalse(st.xp_eligible)

    def test_lap_transition_does_not_contaminate_next_clean_lap(self):
        tracker = LapValidityTracker()
        # Volta 2 invalidada por track cut
        st2 = tracker.update(
            lap_num=2, sim_is_valid_lap=False, sim_time_ms=15000, lap_dist_pct=0.30, native_track_cut=True, source_hint="ACC"
        )
        self.assertFalse(st2.is_valid)
        self.assertIn("TRACK_CUT", st2.invalidation_reasons)

        # Volta 3 começa limpa -> deve ser válida e elegível a XP
        st3 = tracker.update(
            lap_num=3, sim_is_valid_lap=True, sim_time_ms=1000, lap_dist_pct=0.02, tyres_out=0, source_hint="ACC"
        )
        self.assertTrue(st3.is_valid)
        self.assertFalse(st3.off_track_detected)
        self.assertEqual(st3.invalidation_reasons, [])
        self.assertTrue(st3.xp_eligible)
        self.assertEqual(evaluate_lap_xp_reward(st3.is_valid, 100, st3.invalidation_reasons), 100)

    def test_multi_game_normalization_pc_xbox_ps5(self):
        for sim in ("iRacing", "LMU", "ACC", "GT7", "Forza Motorsport", "F1 25"):
            tr = LapValidityTracker()
            st_ok = tr.update(lap_num=1, sim_is_valid_lap=True, sim_time_ms=10000, lap_dist_pct=0.25, source_hint=sim)
            self.assertTrue(st_ok.is_valid, f"{sim} deveria estar válido")
            st_bad = tr.update(lap_num=1, sim_is_valid_lap=False, sim_time_ms=20000, lap_dist_pct=0.50, source_hint=sim)
            self.assertFalse(st_bad.is_valid, f"{sim} deveria estar inválido")
            self.assertEqual(evaluate_lap_xp_reward(st_bad.is_valid, 100, st_bad.invalidation_reasons), 0)


if __name__ == "__main__":
    unittest.main()
