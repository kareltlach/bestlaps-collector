import os
import sys

COLLECTOR_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if COLLECTOR_DIR not in sys.path:
    sys.path.insert(0, COLLECTOR_DIR)

import math
import tempfile
import unittest

from canonical_track import (
    CanonicalTrackStore,
    VariableWidthBoundaryAccumulator,
    compute_track_boundaries,
    compute_track_length_m,
    sanitize_world_coords,
)


class TestCanonicalTrack(unittest.TestCase):
    def _make_circuit(self, n: int = 120):
        return [
            {"x": round(math.cos(2 * math.pi * i / n) * 250.0, 3), "z": round(math.sin(2 * math.pi * i / n) * 160.0, 3)}
            for i in range(n)
        ]

    def test_boundaries_and_length(self):
        pts = self._make_circuit(120)
        left, right = compute_track_boundaries(pts, track_width_m=14.0)
        self.assertEqual(len(left), 120)
        self.assertEqual(len(right), 120)
        # Width between left and right at every point should be ~14.0m
        for l_pt, r_pt in zip(left, right):
            width = math.hypot(l_pt["x"] - r_pt["x"], l_pt["z"] - r_pt["z"])
            self.assertAlmostEqual(width, 14.0, delta=0.1)
        length = compute_track_length_m(pts)
        self.assertGreater(length, 1000.0)

    def test_store_immutability_and_official_payload(self):
        pts = self._make_circuit(100)
        with tempfile.TemporaryDirectory() as tmp:
            store = CanonicalTrackStore(store_dir=tmp)
            g1 = store.get_or_freeze(sim="ACC", track_id="monza", clean_lap_points=pts, track_width_m=14.0)
            self.assertIsNotNone(g1)
            assert g1 is not None
            payload = g1.to_official_track_payload()
            self.assertEqual(payload["game"], "ACC")
            self.assertEqual(payload["track_id"], "monza")
            self.assertEqual(len(payload["left_boundary"]), len(payload["centerline"]))
            self.assertEqual(len(payload["right_boundary"]), len(payload["centerline"]))
            self.assertGreaterEqual(len(payload["markers"]), 3)

            # Subsequent shifted lap must NEVER overwrite canonical track
            shifted = [{"x": p["x"] + 80.0, "z": p["z"] - 60.0} for p in pts]
            g2 = store.get_or_freeze(sim="ACC", track_id="monza", clean_lap_points=shifted, track_width_m=22.0)
            assert g2 is not None
            self.assertEqual(g2.geometry_hash, g1.geometry_hash)
            self.assertEqual(g2.bounds, g1.bounds)

    def test_sanitize_world_coords(self):
        self.assertIsNone(sanitize_world_coords(float("nan"), 0.0, 1.0))
        self.assertIsNone(sanitize_world_coords(1000.0, 0.0, 0.0, prev_x=0.0, prev_z=0.0, max_step_m=250.0))
        self.assertEqual(sanitize_world_coords(10.1234, 2.5, -4.5678, prev_x=9.0, prev_z=-4.0), (10.123, 2.5, -4.568))

    def test_variable_width_accumulator_native_and_envelope(self):
        pts = self._make_circuit(120)
        acc = VariableWidthBoundaryAccumulator(pts, default_half_width_m=5.0)

        # Mode 1: Native track_width_left / track_width_right at straight (bin 15 -> 18m total: 9m + 9m)
        c15 = pts[15]
        acc.ingest_sample(
            lap_dist_pct=15 / 120.0,
            x=c15["x"],
            z=c15["z"],
            on_track=True,
            track_width_left=9.0,
            track_width_right=9.0,
        )

        # Mode 2: Off-track sample at bin 75 must be IGNORED (never pollutes boundary)
        c75 = pts[75]
        nx75, nz75 = acc.normals[75]
        acc.ingest_sample(
            lap_dist_pct=75 / 120.0,
            x=c75["x"] + nx75 * 14.0,
            z=c75["z"] + nz75 * 14.0,
            on_track=False,
        )

        left, right = acc.export_boundaries()
        w15 = math.hypot(left[15]["x"] - right[15]["x"], left[15]["z"] - right[15]["z"])
        w75 = math.hypot(left[75]["x"] - right[75]["x"], left[75]["z"] - right[75]["z"])
        self.assertAlmostEqual(w15, 18.0, delta=0.1)
        self.assertAlmostEqual(w75, 10.0, delta=0.1)


if __name__ == "__main__":
    unittest.main()
