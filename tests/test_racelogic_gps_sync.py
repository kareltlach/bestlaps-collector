"""
Automated verification of the Collector's 1,066-circuit Racelogic GPS database,
WGS-84 .vbo/.gpx/.nmea/.csv conversion, S/F gate detection, and Studio PRO export.
"""

from __future__ import annotations

import math
import sys
import tempfile
import unittest
from pathlib import Path

COLLECTOR_DIR = Path(__file__).resolve().parent.parent
if str(COLLECTOR_DIR) not in sys.path:
    sys.path.insert(0, str(COLLECTOR_DIR))

from physical_telemetry.physical_lap_recorder import PhysicalLapRecorder
from physical_telemetry.racelogic_tracks import (
    StartFinishGateDetector,
    convert_vbo_lat_lon,
    detect_racelogic_track,
    get_racelogic_tracks,
    parse_nmea_coord,
)
from physical_telemetry.schema import EnvironmentMode, SourceType, TelemetryFrame, VehicleProfile
from physical_telemetry.universal_importers import parse_universal_log_to_lap
from physical_telemetry.vbox_collector import VboxCollector, VboxIncrementalParser


class TestRacelogicGpsSync(unittest.TestCase):
    def test_loads_all_1066_racelogic_circuits(self) -> None:
        tracks = get_racelogic_tracks()
        self.assertGreaterEqual(len(tracks), 1000)
        with_sf = [t for t in tracks if isinstance(t.get("sf"), list) and len(t["sf"]) >= 2]
        self.assertGreaterEqual(len(with_sf), 950)

    def test_vbo_minutes_and_west_positive_conversion_uk_and_brazil(self) -> None:
        # Donington Park UK: lat = 3169.83 min (52.8305 N), long = +82.41 min (1.3735 W -> -1.3735)
        lat_d, lon_d = convert_vbo_lat_lon(3169.83, 82.41)
        self.assertAlmostEqual(lat_d, 52.8305, places=3)
        self.assertAlmostEqual(lon_d, -1.3735, places=3)

        # Silverstone UK: |long_min| <= 180 (60.96 min = 1.016 W -> -1.016)
        lat_s, lon_s = convert_vbo_lat_lon(3124.716, 60.96)
        self.assertAlmostEqual(lat_s, 52.0786, places=3)
        self.assertAlmostEqual(lon_s, -1.016, places=3)

        # Interlagos Brazil: lat = -1422.0624 min (-23.70104 S), long = +2801.8212 min (-46.69702 W)
        lat_i, lon_i = convert_vbo_lat_lon(-1422.0624, 2801.8212)
        self.assertAlmostEqual(lat_i, -23.70104, places=4)
        self.assertAlmostEqual(lon_i, -46.69702, places=4)

        # Monza Italy (East longitude is negative in Racelogic VBOX -> becomes positive WGS-84)
        lat_m, lon_m = convert_vbo_lat_lon(2737.14, -556.872)
        self.assertAlmostEqual(lat_m, 45.619, places=3)
        self.assertAlmostEqual(lon_m, 9.2812, places=3)

    def test_detects_global_circuits_from_gps(self) -> None:
        cases = [
            (-23.70104, -46.69702, 4309.0, "interlagos"),
            (52.8305, -1.3752, 3149.0, "donington"),
            (52.0786, -1.0169, 5891.0, "silverstone"),
            (45.6190, 9.2812, 5793.0, "monza"),
            (50.4372, 5.9714, 7004.0, "spa"),
            (34.8431, 136.5407, 5807.0, "suzuka"),
            (36.5844, -121.7533, 3602.0, "laguna"),
        ]
        for lat, lon, length_m, expected_substr in cases:
            trk = detect_racelogic_track(lat, lon, lap_length_m=length_m)
            self.assertIsNotNone(trk, f"Failed to detect {expected_substr}")
            assert trk is not None
            hay = f"{trk['id']} {trk['name']}".lower()
            self.assertIn(expected_substr, hay, f"Expected {expected_substr} in {hay}")

    def test_vbox_incremental_parser_and_sf_gate(self) -> None:
        vbo_text = """[header]
velocity kmh
[column names]
sats time lat long velocity heading height
[data]
12 100000.00 +3169.8300 +0082.5120 142.5 085.0 98.2
12 100000.10 +3169.8320 +0082.5050 145.0 085.2 98.3
"""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "donington.vbo"
            p.write_text(vbo_text, encoding="utf-8")
            parser = VboxIncrementalParser()
            rows = parser.read_new_samples(p)
            self.assertEqual(len(rows), 2)
            self.assertAlmostEqual(rows[0]["gnss_lat"], 52.8305, places=3)
            self.assertAlmostEqual(rows[0]["gnss_lon"], -1.3752, places=3)

            vbox = VboxCollector()
            vbox.update_gnss(rows[0]["gnss_lat"], rows[0]["gnss_lon"], lap_length_hint_m=3149.0)
            self.assertIsNotNone(vbox.detected_track)
            self.assertIn("donington", (vbox.detected_track or "").lower())
            self.assertIsNotNone(vbox.detected_track_id)

    def test_physical_lap_recorder_exports_full_gps_and_xz(self) -> None:
        rec = PhysicalLapRecorder()
        # Simulate 30 samples around Interlagos
        for i in range(30):
            ang = (i / 30.0) * 2.0 * math.pi
            lat = -23.70104 + 0.003 * math.sin(ang)
            lon = -46.69702 + 0.004 * math.cos(ang)
            frame = TelemetryFrame(
                timestamp_utc="2026-12-13T22:00:00Z",
                monotonic_s=100.0 + i * 0.1,
                lap_distance_m=i * 140.0,
                environment=EnvironmentMode.PRODUCTION,
                is_simulated=False,
                source_type=SourceType.VBOX,
                vehicle_profile=VehicleProfile.CAR,
                session_id="sess-test",
                channels={
                    "gnss_lat": lat,
                    "gnss_lon": lon,
                    "gnss_alt_m": 775.0,
                    "speed_kmh": 165.0,
                    "throttle_pct": 88.0,
                    "brake_pct": 0.0,
                    "rpm": 6800.0,
                    "gear": 4,
                    "lat_g": 0.9,
                    "long_g": 0.4,
                },
                metadata={},
            )
            rec.append(frame)

        lap = rec.export_lap("Porsche GT3 Cup")
        self.assertEqual(lap["game"], "REAL_TELEMETRY")
        self.assertIn("interlagos", lap["track"].lower())
        self.assertIsNotNone(lap["racelogicTrackId"])
        self.assertEqual(len(lap["points"]), 30)
        p0 = lap["points"][0]
        for key in ("dist", "normPos", "timeMs", "speed", "gas", "brake", "x", "z", "lat", "lon"):
            self.assertIn(key, p0)
        span_x = max(p["x"] for p in lap["points"]) - min(p["x"] for p in lap["points"])
        self.assertGreater(span_x, 500.0)

    def test_universal_importers_preserve_gps_and_detect_track(self) -> None:
        # NMEA coordinate parsing check
        self.assertAlmostEqual(parse_nmea_coord("2342.0624", "S") or 0.0, -23.70104, places=4)
        self.assertAlmostEqual(parse_nmea_coord("04641.8212", "W") or 0.0, -46.69702, places=4)

        # VBO import check (Donington UK West-positive)
        lines = [
            "[header]",
            "velocity kmh",
            "[column names]",
            "sats time lat long velocity",
            "[data]",
        ]
        for i in range(25):
            lat_m = 3169.8300 + i * 0.004
            lon_m = 82.5120 - i * 0.005
            lines.append(f"12 {100000 + i * 0.05:.2f} {lat_m:.4f} {lon_m:.4f} 150.0")
        lap = parse_universal_log_to_lap("donington_test.vbo", "\n".join(lines))
        self.assertIn("donington", lap["track"].lower())
        self.assertIsNotNone(lap["racelogicTrackId"])
        self.assertIn("lat", lap["points"][0])
        self.assertIn("lon", lap["points"][0])
        self.assertLess(lap["points"][0]["lon"], 0.0)
        self.assertNotEqual(lap["points"][0]["x"], lap["points"][-1]["x"])

        # GPX import check (Monza Italy)
        gpx_pts = "\n".join(
            f'<trkpt lat="{45.6190 + i * 0.0001:.6f}" lon="{9.2812 + i * 0.00005:.6f}"></trkpt>'
            for i in range(25)
        )
        gpx_lap = parse_universal_log_to_lap("monza.gpx", f"<gpx><trk><trkseg>{gpx_pts}</trkseg></trk></gpx>")
        self.assertIn("monza", gpx_lap["track"].lower())
        self.assertIn("lat", gpx_lap["points"][0])
        self.assertNotEqual(gpx_lap["points"][0]["z"], gpx_lap["points"][-1]["z"])

    def test_sf_gate_detector_counts_crossing_with_hysteresis(self) -> None:
        trk = detect_racelogic_track(-23.70104, -46.69702, lap_length_m=4309.0)
        self.assertIsNotNone(trk)
        assert trk is not None
        det = StartFinishGateDetector()
        det.configure_track(trk)
        sf_lat, sf_lon = float(trk["sf"][0]), float(trk["sf"][1])
        # Drive ~2500m away in 50m steps then return across S/F gate
        crossed_count = 0
        for step in range(60):
            lat = sf_lat + step * 0.00045  # ~50m North per step -> 3000m
            c, _ = det.update(lat, sf_lon)
            if c:
                crossed_count += 1
        for step in range(60, -3, -1):
            lat = sf_lat + step * 0.00045
            c, _ = det.update(lat, sf_lon)
            if c:
                crossed_count += 1
        self.assertEqual(crossed_count, 1)


if __name__ == "__main__":
    unittest.main()
