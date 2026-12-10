import math
import os
import struct
import sys
import tempfile
import unittest

COLLECTOR_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if COLLECTOR_DIR not in sys.path:
    sys.path.insert(0, COLLECTOR_DIR)

from canonical_track import (  # noqa: E402
    CanonicalTrackStore,
    parse_ac_fast_lane_ai,
    parse_rf2_lmu_aiw,
)


def _circle_points(radius: float, n: int = 80, offset_x: float = 0.0):
    return [
        {
            "x": round(radius * math.cos(2.0 * math.pi * i / n) + offset_x, 3),
            "z": round(radius * math.sin(2.0 * math.pi * i / n), 3),
        }
        for i in range(n)
    ]


class TestCanonicalTrackGeometry(unittest.TestCase):
    def test_frozen_geometry_is_immutable_across_different_laps_and_offtrack(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            store = CanonicalTrackStore(store_dir=tmpdir)
            lap1_clean = _circle_points(400.0, n=100)
            lap2_offtrack = _circle_points(425.0, n=100, offset_x=25.0)  # +25m off-track

            g1 = store.get_or_freeze(sim="GT7", track_id="Interlagos", clean_lap_points=lap1_clean)
            g2 = store.get_or_freeze(sim="GT7", track_id="Interlagos", clean_lap_points=lap2_offtrack)

            self.assertIsNotNone(g1)
            self.assertIsNotNone(g2)
            # 0.0 px de variação: bounds e hash 100% idênticos!
            self.assertEqual(g1.geometry_hash, g2.geometry_hash)
            self.assertEqual(g1.bounds, g2.bounds)
            self.assertEqual(g1.source, "frozen_clean_lap")

    def test_native_lmu_aiw_extraction(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            aiw_path = os.path.join(tmpdir, "interlagos.AIW")
            with open(aiw_path, "w", encoding="utf-8") as fh:
                for i in range(30):
                    x = 300.0 * math.cos(2.0 * math.pi * i / 30)
                    z = 300.0 * math.sin(2.0 * math.pi * i / 30)
                    fh.write(f"wp_pos=({x:.3f},10.000,{z:.3f})\n")
            pts = parse_rf2_lmu_aiw(aiw_path)
            self.assertIsNotNone(pts)
            self.assertEqual(len(pts), 30)

            store = CanonicalTrackStore(store_dir=tmpdir)
            geom = store.get_or_freeze(sim="LMU", track_id="Interlagos", native_file_path=aiw_path)
            self.assertEqual(geom.source, "native_file")

    def test_native_ac_fast_lane_ai_extraction(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ai_path = os.path.join(tmpdir, "fast_lane.ai")
            count = 40
            with open(ai_path, "wb") as fh:
                fh.write(struct.pack("<4i", 7, count, 0, 0))
                for i in range(count):
                    x = 200.0 * math.cos(2.0 * math.pi * i / count)
                    z = 200.0 * math.sin(2.0 * math.pi * i / count)
                    fh.write(struct.pack("<4fi", x, 5.0, z, float(i * 10), i))
            pts = parse_ac_fast_lane_ai(ai_path)
            self.assertIsNotNone(pts)
            self.assertEqual(len(pts), count)


if __name__ == "__main__":
    unittest.main()
