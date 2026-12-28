"""Durable SQLite inbox and lease-based worker for GitHub webhook deliveries."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Mapping, Optional


@dataclass(frozen=True)
class WebhookDelivery:
    delivery_id: str
    event_name: str
    payload: Mapping[str, Any]
    payload_sha256: str
    attempts: int
    lease_token: str


@dataclass(frozen=True)
class EnqueueResult:
    inserted: bool
    delivery_id: str
    payload_conflict: bool = False


class PermanentDeliveryError(Exception):
    """Raised by a reconciler when a delivery is permanently invalid."""


class SQLiteWebhookStore:
    """SQLite-backed inbox; unique delivery IDs make concurrent ingestion idempotent."""

    def __init__(self, database_path: str, *, busy_timeout_ms: int = 5000) -> None:
        if not database_path:
            raise ValueError("database_path is required")
        self.database_path = str(database_path)
        self.busy_timeout_ms = int(busy_timeout_ms)
        if self.busy_timeout_ms < 1:
            raise ValueError("busy_timeout_ms must be positive")
        self.initialize()
        if self.database_path != ":memory:":
            os.chmod(self.database_path, 0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS github_webhook_deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    event_name TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('queued','processing','processed','retry','dead')),
                    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
                    received_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    next_attempt_at REAL NOT NULL,
                    lease_token TEXT,
                    lease_until REAL,
                    last_error TEXT,
                    result_json TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_github_webhook_due
                    ON github_webhook_deliveries(status, next_attempt_at, received_at);
                """
            )

    def enqueue(
        self,
        delivery_id: str,
        event_name: str,
        payload: Mapping[str, Any],
        payload_sha256: str,
        *,
        now: Optional[float] = None,
    ) -> EnqueueResult:
        if not delivery_id or len(delivery_id) > 255:
            raise ValueError("delivery_id must contain 1..255 characters")
        if not event_name or len(event_name) > 64:
            raise ValueError("event_name must contain 1..64 characters")
        if not isinstance(payload, Mapping):
            raise ValueError("payload must be a mapping")
        if not isinstance(payload_sha256, str) or not re.fullmatch(
            r"[0-9a-f]{64}", payload_sha256
        ):
            raise ValueError("payload_sha256 must be a lowercase SHA-256 hex digest")
        payload_json = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        received_at = time.time() if now is None else float(now)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """INSERT OR IGNORE INTO github_webhook_deliveries
                   (delivery_id,event_name,payload_json,payload_sha256,status,received_at,updated_at,next_attempt_at)
                   VALUES (?,?,?,?, 'queued',?,?,?)""",
                (
                    delivery_id,
                    event_name,
                    payload_json,
                    payload_sha256,
                    received_at,
                    received_at,
                    received_at,
                ),
            )
            inserted = cursor.rowcount == 1
            existing = (
                None
                if inserted
                else connection.execute(
                    "SELECT payload_sha256 FROM github_webhook_deliveries WHERE delivery_id=?",
                    (delivery_id,),
                ).fetchone()
            )
            payload_conflict = bool(
                existing and existing["payload_sha256"] != payload_sha256
            )
            connection.commit()
        return EnqueueResult(
            inserted=inserted,
            delivery_id=delivery_id,
            payload_conflict=payload_conflict,
        )

    def claim_next(
        self,
        *,
        now: Optional[float] = None,
        lease_seconds: int = 60,
        max_attempts: int = 8,
    ) -> Optional[WebhookDelivery]:
        current = time.time() if now is None else float(now)
        if lease_seconds < 1 or max_attempts < 1:
            raise ValueError("lease_seconds and max_attempts must be positive")
        token = str(uuid.uuid4())
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """UPDATE github_webhook_deliveries SET status='dead', last_error='maximum attempts exhausted',
                       lease_token=NULL, lease_until=NULL, updated_at=?
                   WHERE attempts >= ? AND ((status='retry' AND next_attempt_at <= ?)
                     OR (status='processing' AND lease_until <= ?))""",
                (current, max_attempts, current, current),
            )
            row = connection.execute(
                """SELECT * FROM github_webhook_deliveries
                   WHERE ((status IN ('queued','retry') AND next_attempt_at <= ?)
                      OR (status='processing' AND lease_until <= ?))
                     AND attempts < ?
                   ORDER BY received_at, delivery_id LIMIT 1""",
                (current, current, max_attempts),
            ).fetchone()
            if row is None:
                connection.commit()
                return None
            attempts = int(row["attempts"]) + 1
            connection.execute(
                """UPDATE github_webhook_deliveries
                   SET status='processing', attempts=?, lease_token=?, lease_until=?, updated_at=?
                   WHERE delivery_id=?""",
                (attempts, token, current + lease_seconds, current, row["delivery_id"]),
            )
            connection.commit()
        return WebhookDelivery(
            delivery_id=row["delivery_id"],
            event_name=row["event_name"],
            payload=json.loads(row["payload_json"]),
            payload_sha256=row["payload_sha256"],
            attempts=attempts,
            lease_token=token,
        )

    def mark_processed(
        self,
        delivery: WebhookDelivery,
        result: Mapping[str, Any],
        *,
        now: Optional[float] = None,
    ) -> bool:
        current = time.time() if now is None else float(now)
        result_json = json.dumps(
            result, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        with self._connection() as connection:
            cursor = connection.execute(
                """UPDATE github_webhook_deliveries
                   SET status='processed', result_json=?, last_error=NULL, lease_token=NULL,
                       lease_until=NULL, updated_at=?
                   WHERE delivery_id=? AND status='processing' AND lease_token=?""",
                (result_json, current, delivery.delivery_id, delivery.lease_token),
            )
            return cursor.rowcount == 1

    def mark_failed(
        self,
        delivery: WebhookDelivery,
        error: str,
        *,
        now: Optional[float] = None,
        max_attempts: int = 8,
        base_delay_seconds: int = 2,
        max_delay_seconds: int = 900,
    ) -> str:
        current = time.time() if now is None else float(now)
        if max_attempts < 1 or base_delay_seconds < 1 or max_delay_seconds < 1:
            raise ValueError("retry policy values must be positive")
        terminal = delivery.attempts >= max_attempts
        status = "dead" if terminal else "retry"
        delay = min(
            max_delay_seconds, base_delay_seconds * (2 ** max(0, delivery.attempts - 1))
        )
        next_attempt = current if terminal else current + delay
        safe_error = str(error)[:2000]
        with self._connection() as connection:
            cursor = connection.execute(
                """UPDATE github_webhook_deliveries
                   SET status=?, next_attempt_at=?, last_error=?, lease_token=NULL,
                       lease_until=NULL, updated_at=?
                   WHERE delivery_id=? AND status='processing' AND lease_token=?""",
                (
                    status,
                    next_attempt,
                    safe_error,
                    current,
                    delivery.delivery_id,
                    delivery.lease_token,
                ),
            )
            if cursor.rowcount != 1:
                return "stale_lease"
        return status

    def list_dead_letters(self, *, limit: int = 100) -> list[dict[str, Any]]:
        if limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT delivery_id,event_name,attempts,received_at,updated_at,last_error FROM github_webhook_deliveries WHERE status='dead' ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_delivery(self, delivery_id: str) -> Optional[dict[str, Any]]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM github_webhook_deliveries WHERE delivery_id=?",
                (delivery_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["payload"] = json.loads(result.pop("payload_json"))
        result_json = result.pop("result_json")
        result["result"] = json.loads(result_json) if result_json else None
        return result


class DeliveryWorker:
    """Processes claimed events through an injected authoritative reconciler."""

    def __init__(
        self,
        store: SQLiteWebhookStore,
        reconciler: Callable[[WebhookDelivery], Mapping[str, Any]],
        *,
        max_attempts: int = 8,
        lease_seconds: int = 60,
    ) -> None:
        self.store = store
        self.reconciler = reconciler
        self.max_attempts = max_attempts
        self.lease_seconds = lease_seconds

    def run_once(self, *, now: Optional[float] = None) -> str:
        delivery = self.store.claim_next(
            now=now, lease_seconds=self.lease_seconds, max_attempts=self.max_attempts
        )
        if delivery is None:
            return "idle"
        try:
            result = self.reconciler(delivery)
            if not isinstance(result, Mapping):
                raise TypeError("reconciler must return a mapping")
            return (
                "processed"
                if self.store.mark_processed(delivery, result, now=now)
                else "stale_lease"
            )
        except PermanentDeliveryError as exc:
            status = self.store.mark_failed(
                delivery, f"{type(exc).__name__}: {exc}", now=now, max_attempts=1
            )
            return "dead" if status == "dead" else status
        except Exception as exc:
            return self.store.mark_failed(
                delivery,
                f"{type(exc).__name__}: {exc}",
                now=now,
                max_attempts=self.max_attempts,
            )
