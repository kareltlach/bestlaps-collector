import os
import sys
import tempfile
import unittest

COLLECTOR_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if COLLECTOR_DIR not in sys.path:
    sys.path.insert(0, COLLECTOR_DIR)

from auto_updater import (  # noqa: E402
    atomic_replace_binary,
    build_powershell_updater_script,
    compute_download_progress,
    compute_sha256,
    compute_update_window_geometry,
    is_newer_version,
    parse_semver,
    verify_downloaded_binary,
)


class TestAutoUpdater(unittest.TestCase):
    def test_semver_comparison(self):
        self.assertEqual(parse_semver("v2.15.0"), (2, 15, 0))
        self.assertTrue(is_newer_version("2.13.0", "2.15.0"))
        self.assertTrue(is_newer_version("2.14.9", "2.15.0"))
        self.assertFalse(is_newer_version("2.15.0", "2.15.0"))
        self.assertFalse(is_newer_version("2.16.0", "2.15.0"))

    def test_download_progress_0_to_100(self):
        p0 = compute_download_progress(0, 10_000_000, 0.5)
        self.assertEqual(p0.percent, 0)
        p50 = compute_download_progress(5_000_000, 10_000_000, 2.0)
        self.assertEqual(p50.percent, 50)
        self.assertGreater(p50.speed_mbps, 2.0)
        p100 = compute_download_progress(10_000_000, 10_000_000, 4.0)
        self.assertEqual(p100.percent, 100)

    def test_sha256_mismatch_blocks_update(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bin_path = os.path.join(tmpdir, "fake.exe")
            with open(bin_path, "wb") as fh:
                fh.write(b"MZ" + b"\x00" * 1024)

            real_sha = compute_sha256(bin_path)
            ok, sha_out, err = verify_downloaded_binary(
                bin_path, expected_sha256=real_sha, expected_size_bytes=1026
            )
            self.assertTrue(ok)
            self.assertEqual(sha_out, real_sha)
            self.assertEqual(err, "")

            # Hash divergente -> bloqueado
            ok_bad, _, err_bad = verify_downloaded_binary(
                bin_path, expected_sha256="0" * 64, expected_size_bytes=1026
            )
            self.assertFalse(ok_bad)
            self.assertIn("SHA-256", err_bad)

    def test_atomic_replace_removes_old_version_and_leaves_no_backup(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            target_exe = os.path.join(tmpdir, "BestLapCollector.exe")
            staged_exe = os.path.join(tmpdir, "staging_new.exe")
            log_file = os.path.join(tmpdir, "logs", "updater.log")

            with open(target_exe, "wb") as fh:
                fh.write(b"MZ_OLD_VERSION_2_13")
            with open(staged_exe, "wb") as fh:
                fh.write(b"MZ_NEW_VERSION_2_15")

            replaced = atomic_replace_binary(staged_exe, target_exe, log_path=log_file)
            self.assertTrue(replaced)
            # Novo conteúdo no destino oficial
            with open(target_exe, "rb") as fh:
                self.assertEqual(fh.read(), b"MZ_NEW_VERSION_2_15")
            # Sem lixo de backup ou staging
            self.assertFalse(os.path.exists(f"{target_exe}.bak"))
            self.assertFalse(os.path.exists(staged_exe))
            # Log persistente gravado
            self.assertTrue(os.path.isfile(log_file))

    def test_powershell_helper_contains_pid_ppid_and_taskkill_fallback(self):
        script = build_powershell_updater_script(
            old_pid=1234,
            parent_pid=1000,
            staged_exe=r"C:\stage\new.exe",
            target_exe=r"C:\app\BestLapCollector.exe",
            staging_dir=r"C:\stage",
            old_version="2.14.0",
            new_version="2.15.0",
            log_path=r"C:\logs\updater.log",
        )
        self.assertIn("$oldPid = 1234", script)
        self.assertIn("$parentPid = 1000", script)
        self.assertIn("taskkill /F /T /PID", script)
        self.assertIn("--updated-from 2.14.0", script)
        self.assertIn("-WindowStyle Normal", script)
        # Garante que NUNCA executa a partir de $src (evita duas versões coexistindo)
        self.assertNotIn("Start-Process -FilePath $src", script)

    def test_windows_powershell_helper_executes_and_replaces_binary_end_to_end(self):
        if os.name != "nt":
            return
        import subprocess
        import time
        from auto_updater import _resolve_powershell_exe

        with tempfile.TemporaryDirectory() as tmpdir:
            stage_dir = os.path.join(tmpdir, "staging", "2.16.1")
            os.makedirs(stage_dir, exist_ok=True)
            staged_bin = os.path.join(stage_dir, "BestLapCollector_new.exe")
            # Use a harmless .cmd file as the target so Start-Process won't launch a GUI window during tests
            target_bin = os.path.join(tmpdir, "mock_target.cmd")
            relaunch_marker = os.path.join(tmpdir, "relaunched.txt")
            log_file = os.path.join(tmpdir, "logs", "updater.log")

            with open(target_bin, "w", encoding="ascii") as fh:
                fh.write("@echo OLD\r\n")
            with open(staged_bin, "w", encoding="ascii") as fh:
                fh.write(f"@echo %* > \"{relaunch_marker}\"\r\n")

            ps1_path = os.path.join(tmpdir, "run_updater.ps1")
            script = build_powershell_updater_script(
                old_pid=0,
                parent_pid=0,
                staged_exe=staged_bin,
                target_exe=target_bin,
                staging_dir=stage_dir,
                old_version="2.16.0",
                new_version="2.16.1",
                log_path=log_file,
            )
            with open(ps1_path, "w", encoding="utf-8-sig") as fh:
                fh.write(script)

            ps_exe = _resolve_powershell_exe()
            flags = 0x08000000 | 0x00000200
            proc = subprocess.Popen(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", ps1_path],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                close_fds=True,
            )
            proc.wait(timeout=15)

            # Give relaunched .cmd a brief moment to write marker
            deadline = time.time() + 5.0
            while not os.path.exists(relaunch_marker) and time.time() < deadline:
                time.sleep(0.1)

            self.assertTrue(os.path.isfile(log_file), "updater.log was not created by PowerShell helper")
            with open(log_file, "r", encoding="utf-8", errors="ignore") as lf:
                log_text = lf.read()
            self.assertIn("[HELPER] Helper iniciado", log_text)
            self.assertIn("Substituição atômica concluída", log_text)
            self.assertFalse(os.path.exists(f"{target_bin}.bak"))
            self.assertFalse(os.path.exists(staged_bin))
            self.assertTrue(os.path.isfile(relaunch_marker), "Updated binary was not auto-relaunched")
            with open(relaunch_marker, "r", encoding="ascii") as mf:
                self.assertIn("--updated-from 2.16.0", mf.read())

    def test_window_geometry_scales_safely_for_dpi_100_125_150(self):
        for dpi in (1.0, 1.25, 1.5):
            w, h, min_w, min_h = compute_update_window_geometry(1920, 1080, dpi)
            self.assertGreaterEqual(w, min_w)
            self.assertGreaterEqual(h, min_h)
            self.assertLessEqual(w, 1920 - 40)
            self.assertLessEqual(h, 1080 - 80)


if __name__ == "__main__":
    unittest.main()
