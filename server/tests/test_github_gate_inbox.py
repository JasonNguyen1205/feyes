import hashlib
import hmac
import json
import threading

import pytest
from flask import Flask

from src.github_gate.config import GateConfig
from src.github_gate.endpoint import create_webhook_blueprint
from src.github_gate.inbox import (
    DeliveryWorker,
    PermanentDeliveryError,
    SQLiteWebhookStore,
)

SECRET = "test-secret-with-at-least-32-bytes!!"
REPOSITORY = {"id": 1108277770, "full_name": "JasonNguyen1205/feyes"}
HEAD_SHA = "a" * 40
BASE_SHA = "b" * 40
HEAD_REF = "feature/issue-2-opposite-roi-check"


@pytest.fixture
def config():
    return GateConfig(
        "JasonNguyen1205/feyes",
        1108277770,
        11,
        "refs/heads/main",
        "refs/heads/" + HEAD_REF,
        SECRET,
    )


@pytest.fixture
def store(tmp_path):
    return SQLiteWebhookStore(str(tmp_path / "webhook-inbox.sqlite3"))


def payload(action="synchronize", *, number=11, head_sha=HEAD_SHA, base_sha=BASE_SHA):
    return {
        "action": action,
        "repository": dict(REPOSITORY),
        "pull_request": {
            "number": number,
            "state": "open",
            "base": {"ref": "main", "sha": base_sha},
            "head": {"ref": HEAD_REF, "sha": head_sha},
        },
    }


def signed_headers(body, event="pull_request", delivery="delivery-001"):
    signature = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {
        "X-Hub-Signature-256": "sha256=" + signature,
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": delivery,
    }


def test_enqueue_is_durable_across_store_reopen(tmp_path):
    db = str(tmp_path / "durable.sqlite3")
    first = SQLiteWebhookStore(db)
    expected = payload()
    first.enqueue("durable-1", "pull_request", expected, "f" * 64)
    reopened = SQLiteWebhookStore(db)
    row = reopened.get_delivery("durable-1")
    assert row["status"] == "queued"
    assert row["payload"] == expected


def test_duplicate_delivery_id_is_idempotent(store):
    body = payload()
    first = store.enqueue("same-delivery", "pull_request", body, "a" * 64)
    second = store.enqueue("same-delivery", "pull_request", {"changed": True}, "b" * 64)
    assert first.inserted is True
    assert second.inserted is False
    row = store.get_delivery("same-delivery")
    assert row["payload"] == body
    assert row["payload_sha256"] == "a" * 64


def test_concurrent_duplicate_ingestion_creates_one_row(store):
    barrier = threading.Barrier(12)
    results = []
    errors = []

    def enqueue():
        try:
            barrier.wait()
            results.append(
                store.enqueue(
                    "concurrent-duplicate", "pull_request", payload(), "c" * 64
                ).inserted
            )
        except Exception as exc:  # pragma: no cover - asserted empty below
            errors.append(exc)

    threads = [threading.Thread(target=enqueue) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert not errors
    assert sum(results) == 1
    assert store.get_delivery("concurrent-duplicate")["status"] == "queued"


def test_claim_is_exclusive_for_concurrent_workers(store):
    store.enqueue("one", "pull_request", payload(), "d" * 64, now=100)
    barrier = threading.Barrier(2)
    claims = []

    def claim():
        barrier.wait()
        claims.append(store.claim_next(now=100, lease_seconds=30))

    threads = [threading.Thread(target=claim) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert sum(item is not None for item in claims) == 1


def test_expired_lease_can_be_reclaimed_and_old_worker_cannot_commit(store):
    store.enqueue("lease", "pull_request", payload(), "e" * 64, now=100)
    first = store.claim_next(now=100, lease_seconds=10)
    second = store.claim_next(now=111, lease_seconds=10)
    assert first is not None and second is not None
    assert first.lease_token != second.lease_token
    assert not store.mark_processed(first, {"ok": True}, now=112)
    assert store.mark_processed(second, {"ok": True}, now=112)
    assert store.get_delivery("lease")["status"] == "processed"


def test_worker_processes_with_authoritative_reconciler(store):
    store.enqueue("worker-success", "pull_request", payload(), "1" * 64, now=200)
    observed = []

    def reconcile(delivery):
        observed.append(delivery.delivery_id)
        # The reconciler must fetch current PR/head/base/check state from GitHub;
        # the webhook payload itself is only a trigger, not authoritative state.
        return {"decision": "reconciled", "source": "authoritative-github-read"}

    worker = DeliveryWorker(store, reconcile)
    assert worker.run_once(now=200) == "processed"
    assert observed == ["worker-success"]
    assert (
        store.get_delivery("worker-success")["result"]["source"]
        == "authoritative-github-read"
    )


def test_worker_retries_transient_errors_with_bounded_backoff(store):
    store.enqueue("retry", "pull_request", payload(), "2" * 64, now=100)

    def fail(_delivery):
        raise TimeoutError("GitHub API timed out")

    worker = DeliveryWorker(store, fail, max_attempts=3)
    assert worker.run_once(now=100) == "retry"
    row = store.get_delivery("retry")
    assert row["attempts"] == 1
    assert row["next_attempt_at"] == 102
    assert worker.run_once(now=101) == "idle"
    assert worker.run_once(now=102) == "retry"
    assert store.get_delivery("retry")["next_attempt_at"] == 106
    assert worker.run_once(now=106) == "dead"
    assert store.get_delivery("retry")["status"] == "dead"


def test_worker_permanent_error_dead_letters_immediately(store):
    store.enqueue("permanent", "pull_request", payload(), "3" * 64, now=300)
    worker = DeliveryWorker(
        store, lambda _d: (_ for _ in ()).throw(PermanentDeliveryError("invalid scope"))
    )
    assert worker.run_once(now=300) == "dead"
    assert store.get_delivery("permanent")["status"] == "dead"


def test_stale_lease_cannot_overwrite_newer_worker_result(store):
    store.enqueue("stale-worker", "pull_request", payload(), "4" * 64, now=100)
    first = store.claim_next(now=100, lease_seconds=5)
    second = store.claim_next(now=106, lease_seconds=5)
    assert first and second
    assert store.mark_processed(second, {"head_sha": HEAD_SHA}, now=107)
    assert store.mark_failed(first, "late timeout", now=108) == "stale_lease"
    assert store.get_delivery("stale-worker")["status"] == "processed"


def test_blueprint_accepts_valid_delivery_and_reports_duplicate(tmp_path, config):
    app = Flask(__name__)
    store = SQLiteWebhookStore(str(tmp_path / "endpoint.sqlite3"))
    app.register_blueprint(create_webhook_blueprint(config, store))
    client = app.test_client()
    body = json.dumps(payload()).encode()
    headers = signed_headers(body, delivery="endpoint-delivery")
    first = client.post("/integrations/github/webhook", data=body, headers=headers)
    second = client.post("/integrations/github/webhook", data=body, headers=headers)
    assert first.status_code == 202 and first.json["accepted"] is True
    assert second.status_code == 202 and second.json["duplicate"] is True
    assert store.get_delivery("endpoint-delivery")["status"] == "queued"


def test_blueprint_rejects_invalid_signature(tmp_path, config):
    app = Flask(__name__)
    app.register_blueprint(
        create_webhook_blueprint(
            config, SQLiteWebhookStore(str(tmp_path / "auth.sqlite3"))
        )
    )
    response = app.test_client().post(
        "/integrations/github/webhook",
        data=b"{}",
        headers={"X-GitHub-Event": "pull_request"},
    )
    assert response.status_code == 401


def test_blueprint_rejects_invalid_json_after_signature_check(tmp_path, config):
    app = Flask(__name__)
    app.register_blueprint(
        create_webhook_blueprint(
            config, SQLiteWebhookStore(str(tmp_path / "json.sqlite3"))
        )
    )
    body = b"not-json"
    response = app.test_client().post(
        "/integrations/github/webhook", data=body, headers=signed_headers(body)
    )
    assert response.status_code == 400


def test_blueprint_ignores_other_pull_requests(tmp_path, config):
    app = Flask(__name__)
    store = SQLiteWebhookStore(str(tmp_path / "scope.sqlite3"))
    app.register_blueprint(create_webhook_blueprint(config, store))
    body = json.dumps(payload(number=12)).encode()
    response = app.test_client().post(
        "/integrations/github/webhook", data=body, headers=signed_headers(body)
    )
    assert response.status_code == 202
    assert response.json["ignored"] is True
    assert store.get_delivery("delivery-001") is None


def test_blueprint_returns_503_if_durable_store_is_unavailable(tmp_path, config):
    class BrokenStore:
        def enqueue(self, *_args):
            raise OSError("disk unavailable")

    app = Flask(__name__)
    app.register_blueprint(create_webhook_blueprint(config, BrokenStore()))
    body = json.dumps(payload()).encode()
    response = app.test_client().post(
        "/integrations/github/webhook", data=body, headers=signed_headers(body)
    )
    assert response.status_code == 503
    assert response.json["error"] == "durable_acceptance_unavailable"


def test_duplicate_delivery_id_with_different_payload_digest_is_conflict(store):
    first = store.enqueue("conflicting-id", "pull_request", payload(), "a" * 64, now=10)
    second = store.enqueue(
        "conflicting-id", "pull_request", payload(action="closed"), "b" * 64, now=11
    )
    assert first.inserted and not first.payload_conflict
    assert not second.inserted and second.payload_conflict
    assert store.get_delivery("conflicting-id")["payload"]["action"] == "synchronize"


def test_blueprint_returns_conflict_for_delivery_id_payload_mismatch(tmp_path, config):
    app = Flask(__name__)
    store = SQLiteWebhookStore(str(tmp_path / "conflict.sqlite3"))
    app.register_blueprint(create_webhook_blueprint(config, store))
    client = app.test_client()
    first_body = json.dumps(payload()).encode()
    second_body = json.dumps(payload(action="closed")).encode()
    assert (
        client.post(
            "/integrations/github/webhook",
            data=first_body,
            headers=signed_headers(first_body, delivery="same-id"),
        ).status_code
        == 202
    )
    response = client.post(
        "/integrations/github/webhook",
        data=second_body,
        headers=signed_headers(second_body, delivery="same-id"),
    )
    assert response.status_code == 409
    assert response.json["error"] == "delivery_id_payload_conflict"


def test_blueprint_rejects_oversized_payload_before_parsing(tmp_path, config):
    app = Flask(__name__)
    app.register_blueprint(
        create_webhook_blueprint(
            config,
            SQLiteWebhookStore(str(tmp_path / "large.sqlite3")),
            max_payload_bytes=16,
        )
    )
    body = b"x" * 17
    response = app.test_client().post(
        "/integrations/github/webhook", data=body, headers=signed_headers(body)
    )
    assert response.status_code == 413


def test_out_of_order_old_head_and_base_events_do_not_override_authoritative_state(
    store,
):
    old_payload = payload(action="synchronize", head_sha="1" * 40, base_sha="2" * 40)
    current_payload = payload(
        action="synchronize", head_sha="3" * 40, base_sha="4" * 40
    )
    # The older delivery arrives later. Event payloads are triggers only; each
    # worker pass reconciles the current PR from GitHub instead of replaying it.
    store.enqueue("newer-event", "pull_request", current_payload, "5" * 64, now=200)
    store.enqueue("delayed-older-event", "pull_request", old_payload, "6" * 64, now=201)
    authoritative = {"head_sha": "3" * 40, "base_sha": "4" * 40}
    reconciled = []

    def reconcile(delivery):
        reconciled.append((delivery.delivery_id, dict(authoritative)))
        return {
            "observed_head_sha": authoritative["head_sha"],
            "observed_base_sha": authoritative["base_sha"],
            "source": "github-current-pr-read",
        }

    worker = DeliveryWorker(store, reconcile)
    assert worker.run_once(now=202) == "processed"
    assert worker.run_once(now=203) == "processed"
    assert [item[1] for item in reconciled] == [authoritative, authoritative]
    assert (
        store.get_delivery("delayed-older-event")["result"]["observed_head_sha"]
        == "3" * 40
    )


def test_exhausted_processing_lease_is_dead_lettered_after_crash(store):
    store.enqueue("crashed-final-attempt", "pull_request", payload(), "7" * 64, now=100)
    final = store.claim_next(now=100, lease_seconds=5, max_attempts=1)
    assert final is not None and final.attempts == 1
    assert store.claim_next(now=106, lease_seconds=5, max_attempts=1) is None
    assert store.get_delivery("crashed-final-attempt")["status"] == "dead"
    assert store.list_dead_letters()[0]["delivery_id"] == "crashed-final-attempt"


def test_blueprint_queues_check_event_without_pr_association_for_authoritative_reconciliation(
    tmp_path, config
):
    app = Flask(__name__)
    store = SQLiteWebhookStore(str(tmp_path / "unassociated-check.sqlite3"))
    app.register_blueprint(create_webhook_blueprint(config, store))
    check_payload = {
        "repository": dict(REPOSITORY),
        "check_run": {"head_sha": HEAD_SHA, "pull_requests": []},
        "action": "completed",
    }
    body = json.dumps(check_payload).encode()
    response = app.test_client().post(
        "/integrations/github/webhook",
        data=body,
        headers=signed_headers(body, event="check_run", delivery="unassociated-check"),
    )
    assert response.status_code == 202
    assert response.json["accepted"] is True
    assert store.get_delivery("unassociated-check")["status"] == "queued"


def test_sqlite_database_file_is_private(tmp_path):
    import os
    import stat

    path = tmp_path / "private.sqlite3"
    SQLiteWebhookStore(str(path))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_enqueue_rejects_invalid_payload_digest(store):
    with pytest.raises(ValueError, match="SHA-256"):
        store.enqueue("invalid-digest", "pull_request", payload(), "not-a-digest")
