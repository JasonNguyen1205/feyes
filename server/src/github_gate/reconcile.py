"""Authoritative, read-only PR reconciliation and fenced gate-state persistence."""

from __future__ import annotations

import os
import re
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

STATES = {"PENDING", "PASS", "FAIL", "STALE"}


@dataclass(frozen=True)
class PullRequestSnapshot:
    repository_id: int
    number: int
    state: str
    merged: bool
    base_ref: str
    base_sha: str
    head_ref: str
    head_sha: str


@dataclass(frozen=True)
class CheckRunSnapshot:
    name: str
    head_sha: str
    status: str
    conclusion: str | None
    app_id: int | None


class GitHubReadClient(Protocol):
    """Read-only API boundary; implementations must query GitHub, not webhook data."""

    def get_pull_request(self, repository: str, number: int) -> PullRequestSnapshot: ...

    def list_check_runs(
        self, repository: str, head_sha: str
    ) -> Sequence[CheckRunSnapshot]: ...


@dataclass(frozen=True)
class GatePolicy:
    repository_full_name: str
    repository_id: int
    pull_request_number: int
    base_ref: str
    head_ref: str
    trusted_app_id: int
    required_checks: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            self.repository_id <= 0
            or self.pull_request_number <= 0
            or self.trusted_app_id <= 0
        ):
            raise ValueError("repository, PR and trusted App IDs must be positive")
        if not self.required_checks or any(
            not name.strip() for name in self.required_checks
        ):
            raise ValueError("at least one non-empty required check name is required")
        if len(set(self.required_checks)) != len(self.required_checks):
            raise ValueError("required check names must be unique")


@dataclass(frozen=True)
class GateState:
    state: str
    version: int
    head_sha: str | None
    base_sha: str | None
    reason: str
    evaluated_at: float


class SQLiteGateStateStore:
    """Single-scope state with optimistic version CAS; stale workers cannot overwrite."""

    def __init__(self, database_path: str) -> None:
        if not database_path:
            raise ValueError("database_path is required")
        self.database_path = database_path
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                """CREATE TABLE IF NOT EXISTS github_gate_state (
                scope TEXT PRIMARY KEY, state TEXT NOT NULL, version INTEGER NOT NULL,
                head_sha TEXT, base_sha TEXT, reason TEXT NOT NULL, evaluated_at REAL NOT NULL
            )"""
            )
        if self.database_path != ":memory:":
            os.chmod(self.database_path, 0o600)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database_path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=5000")
        return db

    def read(self, scope: str) -> GateState:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM github_gate_state WHERE scope=?", (scope,)
            ).fetchone()
        if row is None:
            return GateState("PENDING", 0, None, None, "not_evaluated", 0.0)
        return GateState(
            row["state"],
            row["version"],
            row["head_sha"],
            row["base_sha"],
            row["reason"],
            row["evaluated_at"],
        )

    def compare_and_set(
        self, scope: str, expected_version: int, state: GateState
    ) -> bool:
        if state.state not in STATES:
            raise ValueError("invalid gate state")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT version FROM github_gate_state WHERE scope=?", (scope,)
            ).fetchone()
            actual = 0 if current is None else int(current["version"])
            if actual != expected_version:
                db.rollback()
                return False
            next_version = expected_version + 1
            db.execute(
                """INSERT INTO github_gate_state(scope,state,version,head_sha,base_sha,reason,evaluated_at)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(scope) DO UPDATE SET state=excluded.state,
                version=excluded.version,head_sha=excluded.head_sha,base_sha=excluded.base_sha,
                reason=excluded.reason,evaluated_at=excluded.evaluated_at""",
                (
                    scope,
                    state.state,
                    next_version,
                    state.head_sha,
                    state.base_sha,
                    state.reason,
                    state.evaluated_at,
                ),
            )
            db.commit()
            return True


def _identity_reason(pr: PullRequestSnapshot, policy: GatePolicy) -> str | None:
    if (
        pr.repository_id != policy.repository_id
        or pr.number != policy.pull_request_number
    ):
        return "repository_or_pr_identity_mismatch"
    if pr.state != "open" or pr.merged:
        return "pull_request_not_open"
    if pr.base_ref != policy.base_ref or pr.head_ref != policy.head_ref:
        return "branch_ref_mismatch"
    if not re.fullmatch(r"[0-9a-fA-F]{40}", pr.head_sha) or not re.fullmatch(
        r"[0-9a-fA-F]{40}", pr.base_sha
    ):
        return "invalid_commit_sha"
    return None


def _check_decision(
    checks: Sequence[CheckRunSnapshot], head_sha: str, policy: GatePolicy
) -> tuple[str, str]:
    trusted = [
        c
        for c in checks
        if c.app_id == policy.trusted_app_id and c.head_sha == head_sha
    ]
    by_name: dict[str, list[CheckRunSnapshot]] = {}
    for check in trusted:
        by_name.setdefault(check.name, []).append(check)
    missing = [name for name in policy.required_checks if name not in by_name]
    if missing:
        return "PENDING", "missing_trusted_checks:" + ",".join(missing)
    pending, failed = [], []
    for name in policy.required_checks:
        runs = by_name[name]
        # The adapter returns the authoritative Check Runs for this SHA. Without
        # stable run ordering metadata, conflicting reruns fail closed rather
        # than allowing an older success to mask a newer/ambiguous failure.
        if any(run.status != "completed" for run in runs):
            pending.append(name)
            continue
        if any(run.conclusion != "success" for run in runs):
            failed.append(name)
    if failed:
        return "FAIL", "required_checks_failed:" + ",".join(failed)
    if pending:
        return "PENDING", "required_checks_in_progress:" + ",".join(pending)
    return "PASS", "all_required_checks_successful_for_exact_head_sha"


class AuthoritativeReconciler:
    def __init__(
        self, client: GitHubReadClient, store: SQLiteGateStateStore, policy: GatePolicy
    ) -> None:
        self.client, self.store, self.policy = client, store, policy
        self.scope = f"{policy.repository_id}:{policy.pull_request_number}"

    def reconcile(self) -> GateState:
        previous = self.store.read(self.scope)
        before = self.client.get_pull_request(
            self.policy.repository_full_name, self.policy.pull_request_number
        )
        reason = _identity_reason(before, self.policy)
        if reason:
            candidate = GateState(
                "FAIL",
                previous.version + 1,
                before.head_sha,
                before.base_sha,
                reason,
                time.time(),
            )
        else:
            decision, detail = _check_decision(
                self.client.list_check_runs(
                    self.policy.repository_full_name, before.head_sha
                ),
                before.head_sha,
                self.policy,
            )
            after = self.client.get_pull_request(
                self.policy.repository_full_name, self.policy.pull_request_number
            )
            if (
                after.head_sha,
                after.base_sha,
                after.state,
                after.merged,
                after.head_ref,
                after.base_ref,
            ) != (
                before.head_sha,
                before.base_sha,
                before.state,
                before.merged,
                before.head_ref,
                before.base_ref,
            ):
                candidate = GateState(
                    "STALE",
                    previous.version + 1,
                    before.head_sha,
                    before.base_sha,
                    "pull_request_changed_during_evaluation",
                    time.time(),
                )
            else:
                candidate = GateState(
                    decision,
                    previous.version + 1,
                    before.head_sha,
                    before.base_sha,
                    detail,
                    time.time(),
                )
        if not self.store.compare_and_set(self.scope, previous.version, candidate):
            return self.store.read(self.scope)
        return self.store.read(self.scope)
