"""
Encrypted Store-and-Forward Disk Buffer, Key Rotation, SHA-256 Session Signing,
and Gzip Batch Compression (strictly isolated between production and sandbox_test).
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .schema import EnvironmentMode


def _get_app_data_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = Path(base) / "BestLaps" / "physical_buffers"
    path.mkdir(parents=True, exist_ok=True)
    return path


class EncryptedSessionBuffer:
    """
    Resilient encrypted local disk buffer with key rotation & SHA-256 integrity signing.
    Production and sandbox_test buffers are stored in separate files so test data
    can never contaminate production sessions.
    """

    def __init__(self, env: EnvironmentMode) -> None:
        self.env = env
        self._dir = _get_app_data_dir()
        self._file = self._dir / f"buffer_{env.value}.enc.jsonl"
        self._key_id, self._key = self._load_or_create_key()

    def _load_or_create_key(self) -> Tuple[str, bytes]:
        env_key = os.environ.get("BESTLAPS_BUFFER_KEY")
        if env_key:
            return ("env-v1", hashlib.sha256(env_key.encode("utf-8")).digest())
        key_file = self._dir / ".buffer_key.json"
        if key_file.exists():
            try:
                data = json.loads(key_file.read_text(encoding="utf-8"))
                return (str(data["key_id"]), base64.b64decode(data["key_b64"]))
            except Exception:
                pass
        return self.rotate_key()

    def rotate_key(self) -> Tuple[str, bytes]:
        """Rotates the local symmetric encryption key."""
        new_key = os.urandom(32)
        key_id = f"k-{hashlib.sha256(new_key[:8]).hexdigest()[:8]}"
        key_file = self._dir / ".buffer_key.json"
        key_file.write_text(
            json.dumps({"key_id": key_id, "key_b64": base64.b64encode(new_key).decode("ascii")}),
            encoding="utf-8",
        )
        self._key_id, self._key = key_id, new_key
        return key_id, new_key

    def _xor_stream(self, payload: bytes, nonce: bytes) -> bytes:
        out = bytearray(len(payload))
        block_idx = 0
        offset = 0
        while offset < len(payload):
            ks = hashlib.sha256(self._key + nonce + block_idx.to_bytes(4, "big")).digest()
            chunk = payload[offset : offset + 32]
            for i, b in enumerate(chunk):
                out[offset + i] = b ^ ks[i]
            offset += len(chunk)
            block_idx += 1
        return bytes(out)

    def sign_batch(self, frames: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Compresses a batch with Gzip and computes SHA-256 session integrity hash."""
        raw_bytes = json.dumps(frames, separators=(",", ":")).encode("utf-8")
        sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
        gz_bytes = gzip.compress(raw_bytes, compresslevel=6)
        return {
            "environment": self.env.value,
            "count": len(frames),
            "sha256": sha256_hex,
            "raw_bytes": len(raw_bytes),
            "gzip_bytes": len(gz_bytes),
            "gzip_b64": base64.b64encode(gz_bytes).decode("ascii"),
        }

    def enqueue_encrypted(self, frames: List[Dict[str, Any]]) -> int:
        """Persists an encrypted + HMAC-authenticated batch to disk for store-and-forward."""
        if not frames:
            return 0
        batch = self.sign_batch(frames)
        plain = json.dumps(batch).encode("utf-8")
        nonce = os.urandom(16)
        cipher = self._xor_stream(plain, nonce)
        mac = hmac.new(self._key, nonce + cipher, hashlib.sha256).hexdigest()
        record = {
            "kid": self._key_id,
            "n": base64.b64encode(nonce).decode("ascii"),
            "c": base64.b64encode(cipher).decode("ascii"),
            "m": mac,
        }
        with open(self._file, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        return len(frames)

    def stats(self) -> Tuple[int, int]:
        if not self._file.exists():
            return (0, 0)
        try:
            size = self._file.stat().st_size
            with open(self._file, "r", encoding="utf-8") as f:
                lines = sum(1 for _ in f)
            return (lines, size)
        except Exception:
            return (0, 0)

    def clear(self) -> None:
        if self._file.exists():
            try:
                self._file.unlink()
            except Exception:
                pass
