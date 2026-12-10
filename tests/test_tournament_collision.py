import json
import os
import sys
import tempfile
import time
import unittest

# Garante import dos módulos do collector
COLLECTOR_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if COLLECTOR_DIR not in sys.path:
    sys.path.insert(0, COLLECTOR_DIR)

from tournament_collision import (  # noqa: E402
    CollisionEvent,
    TournamentCollisionConfig,
    TournamentCollisionDetector,
    TournamentTelemetrySnapshot,
    generate_deterministic_event_id,
    resolve_sim_profile,
)
from tournament_dispatcher import TournamentEventDispatcher  # noqa: E402


def _make_snap(**overrides) -> TournamentTelemetrySnapshot:
    base = dict(
        sim="ACC",
        platform="PC",
        track="monza",
        car="ferrari_296_gt3",
        lap=2,
        sim_time_ms=45000,
        session_type=2,
        is_live=True,
        is_in_pit=False,
        is_valid_lap=True,
        speed_kmh=180.0,
        g_lat=0.8,
        g_lon=0.5,
        g_vert=0.0,
        damage_total=0.0,
        native_incident_count=None,
        native_collision_flag=False,
        nearest_opponent_id=None,
        nearest_opponent_distance_m=None,
        user_id="user-123",
        session_id="sess-abc",
        tournament_id="tourn-01",
    )
    base.update(overrides)
    return TournamentTelemetrySnapshot(**base)


class TestTournamentCollisionDetector(unittest.TestCase):
    def test_all_14_plus_sim_profiles_resolve_cleanly(self):
        sims = [
            "ACC", "AC", "AC EVO", "AC Rally", "LMU", "iRacing",
            "AMS2", "RaceRoom", "F1 24", "F1 25", "GT7",
            "Forza Motorsport", "Forza Horizon 5", "DiRT Rally 2.0",
        ]
        for s in sims:
            p = resolve_sim_profile(s)
            self.assertNotEqual(p.sim_key, "UNKNOWN", f"Simulador não mapeado: {s}")
            self.assertGreater(p.cooldown_s, 0.0)

    def test_pc_shared_memory_with_opponent_detects_collision(self):
        det = TournamentCollisionDetector(TournamentCollisionConfig(enabled=True))
        # Frame anterior em velocidade alta
        self.assertIsNone(det.update(_make_snap(sim="LMU", speed_kmh=210.0, sim_time_ms=40000), now_mono=10.0))
        # Impacto com oponente a 3.2m + perda de velocidade + pico de G
        ev = det.update(
            _make_snap(
                sim="LMU",
                speed_kmh=175.0,
                g_lat=3.5,
                g_lon=3.8,
                nearest_opponent_id="lmu_7",
                nearest_opponent_distance_m=3.2,
                sim_time_ms=40100,
            ),
            now_mono=10.1,
        )
        self.assertIsNotNone(ev)
        self.assertEqual(ev.event_type, "car_to_car_collision")
        self.assertEqual(ev.sim, "LMU")
        self.assertEqual(ev.nearest_opponent_id, "lmu_7")
        self.assertIn("opponent_proximity", ev.source_signals)
        self.assertIn("delta_v", ev.source_signals)

    def test_iracing_native_incident_4x_triggers_collision(self):
        det = TournamentCollisionDetector(TournamentCollisionConfig(enabled=True))
        self.assertIsNone(det.update(_make_snap(sim="iRacing", native_incident_count=0, sim_time_ms=10000), now_mono=5.0))
        ev = det.update(_make_snap(sim="iRacing", native_incident_count=4, sim_time_ms=10200), now_mono=5.2)
        self.assertIsNotNone(ev)
        self.assertEqual(ev.native_incident_delta, 4)
        self.assertIn("native_incident_4x", ev.source_signals)

    def test_console_udp_gt7_requires_both_delta_v_and_peak_g(self):
        det = TournamentCollisionDetector(TournamentCollisionConfig(enabled=True))
        # Velocidade normal
        self.assertIsNone(det.update(_make_snap(sim="GT7", platform="PS5", speed_kmh=200.0, sim_time_ms=20000), now_mono=20.0))
        # Frenagem forte (delta_v=30 mas peak_g=2.1) -> NÃO deve disparar falso positivo
        self.assertIsNone(
            det.update(_make_snap(sim="GT7", platform="PS5", speed_kmh=170.0, g_lon=2.1, sim_time_ms=20100), now_mono=20.1)
        )
        # Impacto real no GT7 (delta_v=35 e peak_g=6.0) -> DEVE disparar
        ev = det.update(
            _make_snap(sim="GT7", platform="PS5", speed_kmh=135.0, g_lat=4.5, g_lon=4.2, sim_time_ms=20200),
            now_mono=20.2,
        )
        self.assertIsNotNone(ev)
        self.assertEqual(ev.sim, "GT7")
        self.assertEqual(ev.platform, "PS5")
        self.assertIn("delta_v", ev.source_signals)
        self.assertIn("peak_g", ev.source_signals)

    def test_false_positive_avoided_kerb_without_opponent_in_acc(self):
        det = TournamentCollisionDetector(TournamentCollisionConfig(enabled=True))
        self.assertIsNone(det.update(_make_snap(sim="ACC", speed_kmh=180.0, sim_time_ms=30000), now_mono=30.0))
        # Zebra agressiva (5.5G, delta_v=20) mas oponente a 45m -> NÃO dispara
        ev = det.update(
            _make_snap(
                sim="ACC",
                speed_kmh=160.0,
                g_lat=5.5,
                nearest_opponent_id="car_2",
                nearest_opponent_distance_m=45.0,
                sim_time_ms=30100,
            ),
            now_mono=30.1,
        )
        self.assertIsNone(ev)

    def test_cooldown_blocks_duplicate_events_at_400hz(self):
        det = TournamentCollisionDetector(TournamentCollisionConfig(enabled=True))
        det.update(_make_snap(sim="ACC", speed_kmh=200.0, sim_time_ms=50000), now_mono=50.0)
        events = []
        # 100 ticks a 400Hz (250ms totais) durante o mesmo impacto
        for i in range(100):
            ev = det.update(
                _make_snap(
                    sim="ACC",
                    speed_kmh=165.0,
                    g_lat=5.0,
                    nearest_opponent_id="car_9",
                    nearest_opponent_distance_m=2.0,
                    sim_time_ms=50000 + i * 2,
                ),
                now_mono=50.0 + i * 0.0025,
            )
            if ev is not None:
                events.append(ev)
        self.assertEqual(len(events), 1)
        summary = det.get_lap_integrity_summary()
        self.assertFalse(summary["clean_lap_no_collision"])
        self.assertEqual(summary["car_to_car_collisions"], 1)

    def test_deterministic_event_id_for_idempotency(self):
        id1 = generate_deterministic_event_id(
            user_id="u1", session_id="s1", sim="ACC", lap=3, sim_time_ms=60100, opponent_id="car_4", bucket_ms=2000
        )
        id2 = generate_deterministic_event_id(
            user_id="u1", session_id="s1", sim="ACC", lap=3, sim_time_ms=61900, opponent_id="car_4", bucket_ms=2000
        )
        id3 = generate_deterministic_event_id(
            user_id="u1", session_id="s1", sim="ACC", lap=3, sim_time_ms=64000, opponent_id="car_4", bucket_ms=2000
        )
        self.assertEqual(id1, id2)
        self.assertNotEqual(id1, id3)


class TestTournamentEventDispatcher(unittest.TestCase):
    def test_dispatcher_resilience_when_api_offline_and_spools_safely(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            spool = os.path.join(tmpdir, "spool.jsonl")
            cfg = TournamentCollisionConfig(
                enabled=True,
                max_retries=2,
                spool_file=spool,
                queue_max_size=16,
            )

            calls = []

            def failing_transport(url, body, headers, timeout):
                calls.append((url, headers.get("Idempotency-Key")))
                return 0, "Connection refused (offline)"

            disp = TournamentEventDispatcher(cfg, transport=failing_transport, auto_start=True)
            ev = CollisionEvent(
                event_id="11111111-2222-3333-4444-555555555555",
                event_type="car_to_car_collision",
                user_id="u1",
                tournament_id="t1",
                session_id="s1",
                sim="GT7",
                platform="PS5",
                track="Interlagos",
                car="Porsche 911 GT3",
                lap=1,
                sim_time_ms=12000,
                speed_before_kmh=180.0,
                speed_after_kmh=140.0,
                delta_v_kmh=40.0,
                peak_g=5.8,
                native_incident_delta=0,
                damage_delta=0.0,
                nearest_opponent_id=None,
                nearest_opponent_distance_m=None,
                source_signals=["delta_v", "peak_g"],
                timestamp_utc="2026-12-10T14:00:00+00:00",
            )
            t0 = time.monotonic()
            ok = disp.enqueue(ev)
            enqueue_ms = (time.monotonic() - t0) * 1000.0
            self.assertTrue(ok)
            self.assertLess(enqueue_ms, 50.0)  # Nunca bloqueia o loop de telemetria

            # Aguarda worker processar e gravar spool
            deadline = time.monotonic() + 5.0
            while disp.failed_count < 1 and time.monotonic() < deadline:
                time.sleep(0.05)
            disp.stop()

            self.assertEqual(disp.failed_count, 1)
            self.assertEqual(disp.spooled_count, 1)
            self.assertGreaterEqual(len(calls), 2)
            self.assertEqual(calls[0][1], ev.event_id)
            self.assertTrue(os.path.isfile(spool))
            with open(spool, "r", encoding="utf-8") as fh:
                line = json.loads(fh.readline())
            self.assertEqual(line["event"]["event_id"], ev.event_id)


if __name__ == "__main__":
    unittest.main()
