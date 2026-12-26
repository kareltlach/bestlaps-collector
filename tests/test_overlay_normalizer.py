import os
import sys

COLLECTOR_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if COLLECTOR_DIR not in sys.path:
    sys.path.insert(0, COLLECTOR_DIR)

import math
import unittest
from overlay_telemetry_normalizer import OverlayTelemetryNormalizer


class TestOverlayTelemetryNormalizer(unittest.TestCase):
    def test_full_telemetry_simulator_acc_preserves_native_and_derives_all_18_overlay_fields(self):
        norm = OverlayTelemetryNormalizer()
        live = {
            "game": "ACC",
            "track": "Interlagos",
            "car": "Ferrari 296 GT3",
            "lap": 2,
            "airTemp": 26.0,
            "roadTemp": 34.5,
            "maxRpm": 8000,
            "point": {
                "speed": 248.0,
                "rpm": 7200,
                "gear": 5,
                "throttle": 0.95,
                "brake": 0.0,
                "clutch": 0.0,
                "steer": 0.12,
                "fuel": 18.0,
                "gLat": 1.45,
                "gLong": 0.42,
                "tyrePressure": [26.8, 26.9, 26.5, 26.6],
                "tyreTemp": [84, 86, 82, 83],
                "brakeTemp": [410, 415, 360, 365],
            },
        }
        out = norm.normalize(live, now_ts=1.0)
        self.assertEqual(out["speedTrapKmh"], 248.0)
        self.assertAlmostEqual(out["rpmPct"], 0.9, places=2)
        self.assertEqual(out["point"]["gLat"], 1.45)
        self.assertEqual(out["point"]["brakeTemp"], [410.0, 415.0, 360.0, 365.0])
        self.assertGreater(out["fuelLapsRemaining"], 0.0)
        self.assertEqual(out["radar_alert"], "FREE")

    def test_partial_udp_console_simulator_derives_gforce_braketemp_fuel_and_zero_nan(self):
        norm = OverlayTelemetryNormalizer()
        # Simulate GT7 / Forza / DiRT Rally with missing G-Force, brakeTemp, tyrePressure, airTemp, maxRpm
        s1 = {
            "game": "GT7",
            "track": "Suzuka",
            "car": "Porsche 911 RSR",
            "lap": 1,
            "point": {"speed": 216.0, "rpm": 6800, "gear": 4, "throttle": 0.0, "brake": 0.85, "steer": 0.35, "fuel": 6.0},
        }
        norm.normalize(s1, now_ts=10.0)
        s2 = {
            "game": "GT7",
            "track": "Suzuka",
            "car": "Porsche 911 RSR",
            "lap": 1,
            "point": {"speed": 180.0, "rpm": 5900, "gear": 3, "throttle": 0.0, "brake": 0.85, "steer": 0.45, "fuel": 5.8},
        }
        out = norm.normalize(s2, now_ts=10.5)
        pt = out["point"]
        # Derived deceleration G-Force must be negative and finite
        self.assertTrue(math.isfinite(pt["gLong"]) and pt["gLong"] < -0.5)
        self.assertTrue(math.isfinite(pt["gLat"]) and pt["gLat"] > 0.2)
        # Derived brake temps heated above baseline
        self.assertEqual(len(pt["brakeTemp"]), 4)
        self.assertGreater(pt["brakeTemp"][0], 220.0)
        # Trail braking score derived from brake + steer overlap
        self.assertGreater(pt["trailBraking"], 0.3)
        # Pit window open because fuel (5.8L) / 2.4L/lap <= 3.0 laps
        self.assertTrue(out["pitWindowOpen"])
        # Safe non-zero fallback weather temps
        self.assertEqual(out["airTemp"], 24.0)
        self.assertEqual(out["roadTemp"], 31.0)


if __name__ == "__main__":
    unittest.main()
