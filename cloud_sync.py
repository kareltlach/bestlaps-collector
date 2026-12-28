"""
BESTLAPS Direct Cloud Sync & Persistent Offline Lap Queue (v2.20.0)

Allows pilots to race with the browser 100% CLOSED (saving 1-2 GB of Chrome/Edge RAM & GPU):
  - Persists every completed lap to %LOCALAPPDATA%\\BESTLAPS\\upload_queue\\<lap_id>.json
    whenever no browser tab is connected (survives crashes, network drops & PC restarts).
  - Uploads HD telemetry (.blap.gz) directly to Supabase Storage (`telemetry-hd`) and inserts
    the lap row directly into `public.laps` via HTTPS REST (with automatic JWT refresh).
  - Event-driven background daemon thread: 0.0% CPU when queue is empty.
"""

from __future__ import annotations

import base64
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import orjson as _orjson
except Exception:
    _orjson = None


def _fast_json_bytes(obj: Any) -> bytes:
    if _orjson is not None:
        try:
            return _orjson.dumps(obj)
        except Exception:
            pass
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")


def _local_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    root = Path(base) / "BESTLAPS"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _ssl_ctx():
    try:
        return ssl.create_default_context()
    except Exception:
        return ssl._create_unverified_context()


class DirectCloudSync:
    """Zero-browser background cloud uploader with persistent disk queue & JWT refresh."""

    def __init__(self) -> None:
        self._root = _local_root()
        self._auth_file = self._root / "cloud_auth.json"
        self._queue_dir = self._root / "upload_queue"
        self._queue_dir.mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = False
        self._auth: Dict[str, str] = self._load_auth()
        self._uploaded_count: int = 0
        self._last_error: str = ""
        self._thread = threading.Thread(target=self._worker_loop, name="bestlaps-cloud-sync", daemon=True)
        self._thread.start()

    def _load_auth(self) -> Dict[str, str]:
        try:
            if self._auth_file.exists():
                data = json.loads(self._auth_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("supabaseUrl") and data.get("userId"):
                    return {k: str(v or "") for k, v in data.items()}
        except Exception:
            pass
        return {}

    def _save_auth(self) -> None:
        try:
            if self._auth and self._auth.get("userId"):
                self._auth_file.write_text(json.dumps(self._auth), encoding="utf-8")
            elif self._auth_file.exists():
                self._auth_file.unlink(missing_ok=True)
        except Exception:
            pass

    def configure_auth(
        self,
        *,
        supabase_url: str,
        anon_key: str,
        access_token: str,
        refresh_token: str,
        user_id: str,
        user_name: str = "",
    ) -> None:
        if not (supabase_url and anon_key and access_token and user_id):
            return
        with self._lock:
            self._auth = {
                "supabaseUrl": supabase_url.rstrip("/"),
                "anonKey": anon_key,
                "accessToken": access_token,
                "refreshToken": refresh_token,
                "userId": user_id,
                "userName": user_name,
            }
            self._last_error = ""
            self._save_auth()
        self._wake.set()

    def clear_auth(self) -> None:
        with self._lock:
            self._auth = {}
            self._last_error = ""
            self._save_auth()

    def is_configured(self) -> bool:
        with self._lock:
            return bool(self._auth.get("supabaseUrl") and self._auth.get("accessToken") and self._auth.get("userId"))

    def queue_count(self) -> int:
        try:
            return sum(1 for _ in self._queue_dir.glob("*.json"))
        except Exception:
            return 0

    def get_status(self) -> Dict[str, Any]:
        return {
            "configured": self.is_configured(),
            "queueCount": self.queue_count(),
            "uploadedCount": self._uploaded_count,
            "lastError": self._last_error,
        }

    def enqueue_lap(self, lap_data: Dict[str, Any]) -> bool:
        """Persist a completed lap to the disk upload queue (survives browser close & PC reboot)."""
        try:
            lap_id = str(lap_data.get("id") or f"lap-{int(time.time() * 1000)}")
            safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in lap_id)
            out_path = self._queue_dir / f"{int(time.time())}_{safe}.json"
            out_path.write_text(json.dumps(lap_data, separators=(",", ":")), encoding="utf-8")
            # Keep at most 50 queued laps to protect disk space
            files = sorted(self._queue_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
            for old_f in files[:-50]:
                old_f.unlink(missing_ok=True)
            self._wake.set()
            return True
        except Exception as exc:
            self._last_error = str(exc)
            return False

    def _http_request(self, req: urllib.request.Request, timeout: int = 20) -> tuple[int, bytes]:
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as resp:
                return int(resp.status), resp.read()
        except urllib.error.HTTPError as he:
            return int(he.code), he.read() if he.fp else b""
        except ssl.SSLError:
            unverified = ssl._create_unverified_context()
            try:
                with urllib.request.urlopen(req, timeout=timeout, context=unverified) as resp:
                    return int(resp.status), resp.read()
            except urllib.error.HTTPError as he:
                return int(he.code), he.read() if he.fp else b""

    def _refresh_access_token(self) -> bool:
        with self._lock:
            url = self._auth.get("supabaseUrl", "")
            anon = self._auth.get("anonKey", "")
            refresh = self._auth.get("refreshToken", "")
        if not (url and anon and refresh):
            return False
        try:
            body = json.dumps({"refresh_token": refresh}).encode("utf-8")
            req = urllib.request.Request(
                f"{url}/auth/v1/token?grant_type=refresh_token",
                data=body,
                headers={"apikey": anon, "Content-Type": "application/json"},
                method="POST",
            )
            status, raw = self._http_request(req, timeout=15)
            if 200 <= status < 300:
                parsed = json.loads(raw.decode("utf-8", errors="ignore"))
                new_at = str(parsed.get("access_token") or "")
                new_rt = str(parsed.get("refresh_token") or refresh)
                if new_at:
                    with self._lock:
                        self._auth["accessToken"] = new_at
                        self._auth["refreshToken"] = new_rt
                        self._save_auth()
                    return True
        except Exception:
            pass
        return False

    def _upload_one_lap(self, lap_data: Dict[str, Any]) -> bool:
        with self._lock:
            auth = dict(self._auth)
        url = auth.get("supabaseUrl", "")
        anon = auth.get("anonKey", "")
        token = auth.get("accessToken", "")
        user_id = auth.get("userId", "")
        if not (url and anon and token and user_id):
            return False

        lap_id = str(lap_data.get("id") or f"lap-{int(time.time() * 1000)}")
        hd_url: Optional[str] = None
        hd_pkt = lap_data.get("hdPacket")

        # 1. Upload .blap.gz HD telemetry to Storage if present
        if isinstance(hd_pkt, dict) and hd_pkt.get("gzipBase64"):
            try:
                gz_bytes = base64.b64decode(str(hd_pkt["gzipBase64"]))
                obj_path = f"{user_id}/{lap_id}.blap.gz"
                st_req = urllib.request.Request(
                    f"{url}/storage/v1/object/telemetry-hd/{obj_path}",
                    data=gz_bytes,
                    headers={
                        "apikey": anon,
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/gzip",
                        "x-upsert": "true",
                    },
                    method="POST",
                )
                st_code, _ = self._http_request(st_req, timeout=25)
                if st_code == 401 and self._refresh_access_token():
                    with self._lock:
                        token = self._auth.get("accessToken", token)
                    st_req.add_header("Authorization", f"Bearer {token}")
                    st_code, _ = self._http_request(st_req, timeout=25)
                if 200 <= st_code < 300:
                    hd_url = f"{url}/storage/v1/object/public/telemetry-hd/{obj_path}"
            except Exception:
                pass

        raw_pts = lap_data.get("points") or []
        if isinstance(raw_pts, list) and len(raw_pts) > 1200:
            step = (len(raw_pts) - 1) / 1199.0
            compact_pts = [raw_pts[int(round(i * step))] for i in range(1200)]
        else:
            compact_pts = raw_pts if isinstance(raw_pts, list) else []

        # 2. Insert row into public.laps (idempotent via Prefer: resolution=merge-duplicates)
        row = {
            "id": lap_id,
            "owner_id": user_id,
            "is_public": True,
            "game": str(lap_data.get("game") or "ACC"),
            "track": str(lap_data.get("track") or "Unknown"),
            "car": str(lap_data.get("car") or "Unknown"),
            "lap_time_ms": int(lap_data.get("lapTimeMs") or 0),
            "sectors_ms": lap_data.get("sectorsMs") or [],
            "is_valid_lap": bool(lap_data.get("isValidLap", True)),
            "air_temp": lap_data.get("airTemp"),
            "road_temp": lap_data.get("roadTemp"),
            "fuel_start": lap_data.get("fuelStart"),
            "fuel_end": lap_data.get("fuelEnd"),
            "fuel_used": lap_data.get("fuelUsed"),
            "fuel_xlap": lap_data.get("fuelXLap"),
            "tyre_wear": lap_data.get("tyreWear"),
            "track_length": lap_data.get("trackLength"),
            "invalid_point": lap_data.get("invalidPoint"),
            "points": compact_pts,
            "recorded_at": lap_data.get("recordedAt") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "session_type": lap_data.get("sessionType"),
            "hd_telemetry_url": hd_url,
            "hd_sample_rate_hz": lap_data.get("hdSampleRateHz"),
            "hd_channels": lap_data.get("hdChannels"),
            "hd_size_bytes": lap_data.get("hdSizeBytes"),
            "input_device": lap_data.get("inputDevice"),
            "incidents_count": int(lap_data.get("incidentsCount") or 0),
            "device_type": lap_data.get("device_type"),
            "device_brand": lap_data.get("device_brand"),
            "device_model": lap_data.get("device_model"),
            "device_label": lap_data.get("device_label"),
        }

        body = _fast_json_bytes(row)
        req = urllib.request.Request(
            f"{url}/rest/v1/laps?on_conflict=id",
            data=body,
            headers={
                "apikey": anon,
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
            method="POST",
        )
        code, resp_bytes = self._http_request(req, timeout=25)
        if code == 401 and self._refresh_access_token():
            with self._lock:
                token = self._auth.get("accessToken", token)
            req = urllib.request.Request(
                f"{url}/rest/v1/laps?on_conflict=id",
                data=body,
                headers={
                    "apikey": anon,
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Prefer": "resolution=merge-duplicates,return=minimal",
                },
                method="POST",
            )
            code, resp_bytes = self._http_request(req, timeout=25)

        if 200 <= code < 300 or code == 409:
            self._uploaded_count += 1
            self._last_error = ""
            print(f"[CLOUD SYNC] Uploaded lap {lap_id} directly to Supabase (browser-free!)")
            return True

        self._last_error = f"HTTP {code}: {resp_bytes.decode('utf-8', errors='ignore')[:120]}"
        return False

    def _worker_loop(self) -> None:
        while not self._stop:
            # Event-driven wait: 0% CPU when idle!
            self._wake.wait(timeout=15.0)
            self._wake.clear()
            if self._stop or not self.is_configured():
                continue
            try:
                files = sorted(self._queue_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
                for q_file in files:
                    if self._stop:
                        break
                    try:
                        lap_data = json.loads(q_file.read_text(encoding="utf-8"))
                        if self._upload_one_lap(lap_data):
                            q_file.unlink(missing_ok=True)
                        else:
                            # Network or auth temporarily unavailable — retry on next cycle
                            break
                    except Exception as exc:
                        self._last_error = str(exc)
                        break
            except Exception:
                pass
