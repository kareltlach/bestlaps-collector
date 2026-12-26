import os
import sys

COLLECTOR_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if COLLECTOR_DIR not in sys.path:
    sys.path.insert(0, COLLECTOR_DIR)

import math
import unittest
from radar_engine import (
    build_radar_payload,
    compute_iracing_radar,
    compute_relative_radar_blips,
    rotate_world_delta_to_car_frame,
)


class TestRadarEngine(unittest.TestCase):
    def test_yaw_rotation_0_90_180_270_keeps_right_car_on_right(self):
        # For every heading (0°, 90°, 180°, 270°), place an opponent 3.0m strictly to the player's RIGHT
        for clockwise in (False, True):
            for deg in (0, 90, 180, 270):
                yaw = math.radians(deg)
                if clockwise:
                    fwd_x, fwd_z = math.sin(yaw), math.cos(yaw)
                else:
                    fwd_x, fwd_z = -math.sin(yaw), math.cos(yaw)
                right_x, right_z = fwd_z, -fwd_x
                opp_world_dx = right_x * 3.0
                opp_world_dz = right_z * 3.0

                ldx, ldz = rotate_world_delta_to_car_frame(opp_world_dx, opp_world_dz, yaw, clockwise_yaw=clockwise)
                self.assertAlmostEqual(ldx, 3.0, places=2, msg=f"cw={clockwise} deg={deg}")
                self.assertAlmostEqual(ldz, 0.0, places=2, msg=f"cw={clockwise} deg={deg}")

    def test_pit_lane_and_self_filtering_in_3d_simulators(self):
        opps = [
            {"is_player": True, "x": 100.0, "z": 200.0},
            {"x": 102.5, "z": 200.0, "in_pit": True},   # should be filtered out (player on track)
            {"x": 103.0, "z": 201.0, "disconnected": True},  # filtered out
            {"x": float("nan"), "z": 200.0},            # NaN filtered out
            {"x": 103.0, "z": 202.0, "in_pit": False},  # valid car on right-ahead
        ]
        blips = compute_relative_radar_blips(100.0, 200.0, 0.0, opps, player_in_pit=False)
        self.assertEqual(len(blips), 1)
        self.assertAlmostEqual(blips[0]["dx"], 3.0, places=2)
        self.assertAlmostEqual(blips[0]["dz"], 2.0, places=2)

    def test_iracing_spotter_and_lap_dist_pct_mapping(self):
        # CarLeftRight = 4 (3-WIDE) with wrap-around across start/finish line
        opps = [
            {"lap_dist_pct": 0.9995, "in_pit": False},
            {"lap_dist_pct": 0.0005, "in_pit": False},
            {"lap_dist_pct": 0.0002, "in_pit": True},  # pit car ignored
        ]
        blips, alert = compute_iracing_radar(4, 0.0001, 4000.0, opps, player_in_pit=False)
        self.assertEqual(alert, "3-WIDE")
        self.assertEqual(len(blips), 2)
        for b in blips:
            self.assertTrue(math.isfinite(b["dx"]) and math.isfinite(b["dz"]))

    def test_all_14_plus_simulators_never_raise_or_emit_nan(self):
        games = [
            "ACC", "AC", "AC EVO", "AC Rally", "LMU", "iRacing", "AMS2",
            "RaceRoom", "F1 24", "F1 25", "Forza Motorsport", "Forza Horizon 5",
            "Forza Horizon 6", "GT7", "DiRT Rally", "DiRT Rally 2.0",
        ]
        for g in games:
            payload = build_radar_payload({"game": g, "x": float("nan"), "z": None, "opponents": None})
            self.assertIn("nearby_cars", payload)
            self.assertEqual(payload["radar_alert"], "FREE")
            self.assertEqual(payload["nearby_cars"], [])


if __name__ == "__main__":
    unittest.main()
