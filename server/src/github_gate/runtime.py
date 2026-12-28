"""Opt-in host lifecycle for the FEYES GitHub PR gate."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from flask import Flask

from .config import GateConfig, GitHubAppCredentials
from .endpoint import create_webhook_blueprint
from .inbox import SQLiteWebhookStore
from .integration import create_github_delivery_worker
from .reconcile import GatePolicy, SQLiteGateStateStore

logger = logging.getLogger(__name__)


class RuntimeConfigurationError(ValueError):
    """Raised when an explicitly enabled gate has incomplete configuration."""


@dataclass
class GitHubGateRuntime:
    worker: object
    stop_event: threading.Event
    thread: threading.Thread

    def stop(self, timeout: float = 5.0) -> bool:
        self.stop_event.set()
        self.thread.join(timeout=max(0.0, timeout))
        return not self.thread.is_alive()


def _worker_loop(worker, stop_event: threading.Event, poll_interval: float) -> None:
    while not stop_event.is_set():
        try:
            outcome = worker.run_once()
            if outcome == "idle":
                stop_event.wait(poll_interval)
        except Exception:
            logger.exception("GitHub gate worker iteration failed")
            stop_event.wait(poll_interval)


def start_github_gate(
    app: Flask,
    *,
    environ=None,
    worker_factory: Callable = create_github_delivery_worker,
    poll_interval: float = 1.0,
) -> GitHubGateRuntime | None:
    """Register and start the gate only when FEYES_GITHUB_GATE_ENABLED is true."""
    env = os.environ if environ is None else environ
    enabled = str(env.get("FEYES_GITHUB_GATE_ENABLED", "false")).strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        return None
    if poll_interval <= 0:
        raise RuntimeConfigurationError("poll_interval must be positive")

    try:
        gate_config = GateConfig.from_env(env)
        credentials = GitHubAppCredentials.from_env(env)
        required_checks = tuple(
            item.strip()
            for item in env["FEYES_GITHUB_GATE_REQUIRED_CHECKS"].split(",")
            if item.strip()
        )
        policy = GatePolicy(
            repository_full_name=gate_config.repository_full_name,
            repository_id=gate_config.repository_id,
            pull_request_number=gate_config.pull_request_number,
            base_ref=gate_config.base_ref.removeprefix("refs/heads/"),
            head_ref=gate_config.head_ref.removeprefix("refs/heads/"),
            trusted_app_id=credentials.app_id,
            required_checks=required_checks,
        )
        data_dir_value = env.get("FEYES_GITHUB_GATE_DATA_DIR", "")
        if not data_dir_value:
            raise RuntimeConfigurationError(
                "FEYES_GITHUB_GATE_DATA_DIR is required when enabled"
            )
        data_dir = Path(data_dir_value).expanduser().resolve()
        if not data_dir.is_dir():
            raise RuntimeConfigurationError(
                "FEYES_GITHUB_GATE_DATA_DIR must be an existing directory"
            )
        if data_dir.stat().st_mode & 0o077:
            raise RuntimeConfigurationError(
                "FEYES_GITHUB_GATE_DATA_DIR must not be accessible by group or others"
            )
        inbox_path = data_dir / "github_webhook_inbox.sqlite3"
        state_path = data_dir / "github_gate_state.sqlite3"
    except (KeyError, ValueError, OSError) as exc:
        raise RuntimeConfigurationError(
            f"GitHub gate configuration invalid: {exc}"
        ) from exc

    inbox = SQLiteWebhookStore(str(inbox_path))
    state_store = SQLiteGateStateStore(str(state_path))
    worker = worker_factory(inbox, credentials, policy, state_store)
    app.register_blueprint(create_webhook_blueprint(gate_config, inbox))

    stop_event = threading.Event()
    thread = threading.Thread(
        target=_worker_loop,
        args=(worker, stop_event, poll_interval),
        name="feyes-github-gate-worker",
        daemon=True,
    )
    thread.start()
    logger.info(
        "GitHub PR gate runtime enabled for %s PR #%s",
        gate_config.repository_full_name,
        gate_config.pull_request_number,
    )
    return GitHubGateRuntime(worker, stop_event, thread)
