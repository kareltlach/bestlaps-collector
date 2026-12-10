"""
BESTLAPS Tournament Event Dispatcher (v2.15.0)

Fila em memória limitada (non-blocking) + worker daemon assíncrono para envio
idempotente de eventos de colisão/pontuação ao backend da bestlaps.pro.

Garantias:
  - enqueue() NUNCA bloqueia o loop crítico de telemetria (100-400 Hz).
  - Em saturação extrema, descarta o item mais antigo para preservar memória.
  - Envio com header Idempotency-Key + campo event_id.
  - Retry com backoff exponencial leve em erros de rede / 5xx.
  - Fallback seguro (spool local JSONL + log) quando API está offline ou 404.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple
import urllib.error
import urllib.request

from tournament_collision import CollisionEvent, TournamentCollisionConfig

logger = logging.getLogger("bestlaps.tournament_dispatcher")

# Assinatura do transporte HTTP injetável: (url, payload_bytes, headers, timeout) -> (status_code, error_msg)
HttpTransport = Callable[[str, bytes, Dict[str, str], float], Tuple[int, Optional[str]]]


def _default_http_transport(
    url: str,
    body: bytes,
    headers: Dict[str, str],
    timeout: float,
) -> Tuple[int, Optional[str]]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.getcode() or 200), None
    except urllib.error.HTTPError as exc:
        return int(exc.code), str(exc)
    except Exception as exc:
        return 0, str(exc)


class TournamentEventDispatcher:
    def __init__(
        self,
        config: Optional[TournamentCollisionConfig] = None,
        *,
        auth_token_provider: Optional[Callable[[], Optional[str]]] = None,
        transport: Optional[HttpTransport] = None,
        auto_start: bool = True,
    ) -> None:
        self.config = config or TournamentCollisionConfig()
        self._auth_token_provider = auth_token_provider
        self._transport: HttpTransport = transport or _default_http_transport
        self._queue: "queue.Queue[Optional[CollisionEvent]]" = queue.Queue(
            maxsize=max(16, int(self.config.queue_max_size))
        )
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        # Métricas observáveis
        self.enqueued_count: int = 0
        self.dropped_count: int = 0
        self.sent_count: int = 0
        self.failed_count: int = 0
        self.spooled_count: int = 0

        if auto_start and self.config.enabled:
            self.start()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._worker_loop,
            name="bestlaps-tournament-dispatcher",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout_s: float = 2.0) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout_s)

    def enqueue(self, event: CollisionEvent) -> bool:
        """Enfileira sem bloquear. Se cheia, descarta o mais antigo."""
        if not self.config.enabled:
            return False
        try:
            self._queue.put_nowait(event)
            self.enqueued_count += 1
            return True
        except queue.Full:
            try:
                self._queue.get_nowait()
                self.dropped_count += 1
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(event)
                self.enqueued_count += 1
                return True
            except queue.Full:
                self.dropped_count += 1
                return False

    def _spool_event(self, event: CollisionEvent, reason: str) -> None:
        path = self.config.spool_file
        if not path:
            return
        try:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            record = {
                "spooled_at": time.time(),
                "reason": reason,
                "event": event.to_payload(),
            }
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            self.spooled_count += 1
        except Exception as exc:
            logger.debug("[TOURNAMENT-DISPATCHER] Falha ao gravar spool local: %s", exc)

    def _dispatch_one(self, event: CollisionEvent) -> bool:
        url = f"{self.config.api_base_url.rstrip('/')}/{self.config.endpoint_path.lstrip('/')}"
        body = json.dumps(event.to_payload(), ensure_ascii=False).encode("utf-8")
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Idempotency-Key": event.event_id,
            "X-Bestlaps-Collector-Version": event.collector_version,
        }
        if self._auth_token_provider:
            try:
                tok = self._auth_token_provider()
                if tok:
                    headers["Authorization"] = f"Bearer {tok}"
            except Exception:
                pass

        attempts = max(1, int(self.config.max_retries))
        last_err = "unknown"
        for attempt in range(attempts):
            status, err = self._transport(url, body, headers, self.config.http_timeout_s)
            if 200 <= status < 300:
                self.sent_count += 1
                return True
            # 4xx permanentes (ex: 400, 401, 403, 404, 409) -> não faz retry infinito
            if 400 <= status < 500:
                if status == 409:
                    # Conflito de idempotência: evento já processado pelo backend
                    self.sent_count += 1
                    return True
                last_err = f"HTTP {status}: {err or 'client_error'}"
                break
            # 0 (timeout/rede) ou 5xx -> retry com backoff exponencial leve
            last_err = f"HTTP {status}: {err or 'network_error'}"
            if attempt + 1 < attempts and not self._stop_event.is_set():
                backoff = min(4.0, 0.5 * (2 ** attempt))
                self._stop_event.wait(backoff)

        self.failed_count += 1
        self._spool_event(event, last_err)
        if self.config.debug:
            logger.info("[TOURNAMENT-DISPATCHER] Evento %s não enviado (%s); spool=%s", event.event_id, last_err, bool(self.config.spool_file))
        return False

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                self._queue.task_done()
                break
            try:
                self._dispatch_one(item)
            except Exception as exc:
                self.failed_count += 1
                logger.debug("[TOURNAMENT-DISPATCHER] Erro inesperado no worker: %s", exc)
            finally:
                self._queue.task_done()
