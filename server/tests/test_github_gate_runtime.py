from __future__ import annotations

import os
import stat
import threading

import pytest
from flask import Flask

from src.github_gate.runtime import RuntimeConfigurationError, start_github_gate


def _environment(data_dir):
    return {
        "FEYES_GITHUB_GATE_ENABLED": "true",
        "FEYES_GITHUB_GATE_REPOSITORY": "JasonNguyen1205/feyes",
        "FEYES_GITHUB_GATE_REPOSITORY_ID": "1108277770",
        "FEYES_GITHUB_GATE_PULL_REQUEST": "11",
        "FEYES_GITHUB_GATE_BASE_REF": "refs/heads/main",
        "FEYES_GITHUB_GATE_HEAD_REF": "refs/heads/feature/issue-2-opposite-roi-check",
        "FEYES_GITHUB_WEBHOOK_SECRET": "x" * 40,
        "FEYES_GITHUB_APP_ID": "12345",
        "FEYES_GITHUB_APP_INSTALLATION_ID": "67890",
        "FEYES_GITHUB_APP_PRIVATE_KEY_PEM": "-----BEGIN PRIVATE KEY-----placeholder-----END PRIVATE KEY-----",
        "FEYES_GITHUB_GATE_REQUIRED_CHECKS": "server-regression,client-regression",
        "FEYES_GITHUB_GATE_DATA_DIR": str(data_dir),
    }


def test_gate_runtime_is_disabled_by_default_and_does_not_register_routes():
    app = Flask(__name__)
    runtime = start_github_gate(app, environ={})
    assert runtime is None
    assert not any(
        rule.rule == "/integrations/github/webhook" for rule in app.url_map.iter_rules()
    )


def test_enabled_runtime_registers_webhook_and_stops_worker(tmp_path):
    app = Flask(__name__)
    called = threading.Event()

    class FakeWorker:
        def run_once(self):
            called.set()
            return "idle"

    def factory(inbox, credentials, policy, state_store):
        assert policy.repository_id == 1108277770
        assert policy.required_checks == ("server-regression", "client-regression")
        return FakeWorker()

    runtime = start_github_gate(
        app, environ=_environment(tmp_path), worker_factory=factory, poll_interval=0.01
    )
    assert runtime is not None
    assert called.wait(1.0)
    assert any(
        rule.rule == "/integrations/github/webhook" for rule in app.url_map.iter_rules()
    )
    assert (tmp_path / "github_webhook_inbox.sqlite3").is_file()
    assert (tmp_path / "github_gate_state.sqlite3").is_file()
    assert (
        stat.S_IMODE(os.stat(tmp_path / "github_webhook_inbox.sqlite3").st_mode)
        == 0o600
    )
    assert (
        stat.S_IMODE(os.stat(tmp_path / "github_gate_state.sqlite3").st_mode) == 0o600
    )
    assert runtime.stop(timeout=1.0)
    assert not runtime.thread.is_alive()


def test_enabled_runtime_rejects_missing_configuration_before_registration():
    app = Flask(__name__)
    with pytest.raises(RuntimeConfigurationError):
        start_github_gate(app, environ={"FEYES_GITHUB_GATE_ENABLED": "true"})
    assert not any(
        rule.rule == "/integrations/github/webhook" for rule in app.url_map.iter_rules()
    )


def test_enabled_runtime_requires_existing_data_directory(tmp_path):
    app = Flask(__name__)
    env = _environment(tmp_path / "does-not-exist")
    with pytest.raises(RuntimeConfigurationError, match="existing directory"):
        start_github_gate(app, environ=env)
    assert not any(
        rule.rule == "/integrations/github/webhook" for rule in app.url_map.iter_rules()
    )


def test_enabled_runtime_rejects_non_private_data_directory(tmp_path):
    app = Flask(__name__)
    tmp_path.chmod(0o755)
    env = _environment(tmp_path)
    with pytest.raises(RuntimeConfigurationError, match="group or others"):
        start_github_gate(app, environ=env)
    assert not any(
        rule.rule == "/integrations/github/webhook" for rule in app.url_map.iter_rules()
    )
