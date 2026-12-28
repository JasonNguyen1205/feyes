import base64
import json
from datetime import UTC, datetime, timedelta

import pytest
import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from src.github_gate.config import GitHubAppCredentials
from src.github_gate.github_client import GitHubRESTReadClient
from src.github_gate.inbox import DeliveryWorker, SQLiteWebhookStore
from src.github_gate.integration import (
    create_github_delivery_worker,
    create_reconciliation_handler,
)
from src.github_gate.reconcile import GatePolicy, SQLiteGateStateStore
from src.github_gate.tokens import (
    GitHubAuthenticationError,
    GitHubInstallationTokenProvider,
    GitHubPermanentError,
    GitHubRetryableError,
    create_app_jwt,
)

REPO_ID = 1108277770
HEAD = "a" * 40
BASE = "b" * 40
REPO = "JasonNguyen1205/feyes"


class Response:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body or {}
        self.headers = headers or {}

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, posts=None, gets=None):
        self.posts = list(posts or [])
        self.gets = list(gets or [])
        self.post_calls = []
        self.get_calls = []

    def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        result = self.posts.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def get(self, url, **kwargs):
        self.get_calls.append((url, kwargs))
        result = self.gets.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def credentials():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return GitHubAppCredentials(12345, 67890, pem)


def token_response(token="installation-token", expiry=None):
    expiry = expiry or (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    return Response(201, {"token": token, "expires_at": expiry})


def test_app_jwt_is_rs256_and_has_expected_claims(credentials):
    now = 1_800_000_000
    token = create_app_jwt(credentials, now=now)
    header, claims, signature = token.split(".")
    decode = lambda part: json.loads(
        base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    )
    assert decode(header) == {"alg": "RS256", "typ": "JWT"}
    assert decode(claims) == {"iat": now - 60, "exp": now + 540, "iss": "12345"}
    public_key = serialization.load_pem_private_key(
        credentials.private_key_pem.encode(), None
    ).public_key()
    public_key.verify(
        base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)),
        f"{header}.{claims}".encode(),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )


def test_installation_token_is_repository_scoped_and_cached(credentials):
    session = FakeSession(posts=[token_response()])
    provider = GitHubInstallationTokenProvider(credentials, session=session)
    assert provider.get_installation_token(REPO_ID) == "installation-token"
    assert provider.get_installation_token(REPO_ID) == "installation-token"
    assert len(session.post_calls) == 1
    url, kwargs = session.post_calls[0]
    assert url.endswith("/app/installations/67890/access_tokens")
    assert kwargs["json"] == {
        "repository_ids": [REPO_ID],
        "permissions": {"checks": "read", "pull_requests": "read"},
    }
    assert kwargs["headers"]["Authorization"].startswith("Bearer ")


def test_installation_token_cache_isolated_by_repository(credentials):
    session = FakeSession(posts=[token_response("token-a"), token_response("token-b")])
    provider = GitHubInstallationTokenProvider(credentials, session=session)
    assert provider.get_installation_token(REPO_ID) == "token-a"
    assert provider.get_installation_token(REPO_ID + 1) == "token-b"
    assert len(session.post_calls) == 2


def test_expired_token_is_refreshed(credentials):
    now = [1000.0]
    session = FakeSession(
        posts=[
            token_response("first", datetime.fromtimestamp(1150, UTC).isoformat()),
            token_response("second", datetime.fromtimestamp(5000, UTC).isoformat()),
        ]
    )
    provider = GitHubInstallationTokenProvider(
        credentials, session=session, clock=lambda: now[0], refresh_skew_seconds=120
    )
    assert provider.get_installation_token(REPO_ID) == "first"
    now[0] = 1100
    assert provider.get_installation_token(REPO_ID) == "second"
    assert len(session.post_calls) == 2


@pytest.mark.parametrize(
    "status,error",
    [
        (401, GitHubAuthenticationError),
        (403, GitHubAuthenticationError),
        (429, GitHubRetryableError),
        (503, GitHubRetryableError),
        (422, GitHubPermanentError),
    ],
)
def test_installation_token_http_error_classification(credentials, status, error):
    provider = GitHubInstallationTokenProvider(
        credentials, session=FakeSession(posts=[Response(status)])
    )
    with pytest.raises(error):
        provider.get_installation_token(REPO_ID)


def test_installation_token_network_error_is_retryable(credentials):
    provider = GitHubInstallationTokenProvider(
        credentials, session=FakeSession(posts=[requests.Timeout()])
    )
    with pytest.raises(GitHubRetryableError):
        provider.get_installation_token(REPO_ID)


def test_installation_token_rejects_expired_response(credentials):
    expiry = datetime.now(UTC) - timedelta(minutes=1)
    provider = GitHubInstallationTokenProvider(
        credentials,
        session=FakeSession(posts=[token_response(expiry=expiry.isoformat())]),
    )
    with pytest.raises(GitHubPermanentError):
        provider.get_installation_token(REPO_ID)


class StaticToken:
    def get_installation_token(self, repository_id):
        assert repository_id == REPO_ID
        return "secret-token"


def test_read_client_fetches_repository_and_pr_snapshot():
    session = FakeSession(
        gets=[
            Response(body={"id": REPO_ID}),
            Response(
                body={
                    "number": 11,
                    "state": "open",
                    "merged": False,
                    "base": {"ref": "main", "sha": BASE},
                    "head": {"ref": "feature/issue-2-opposite-roi-check", "sha": HEAD},
                }
            ),
        ]
    )
    client = GitHubRESTReadClient(StaticToken(), REPO_ID, session=session)
    result = client.get_pull_request(REPO, 11)
    assert result.repository_id == REPO_ID
    assert result.head_sha == HEAD and result.base_sha == BASE
    assert len(session.get_calls) == 2
    assert all(
        call[1]["headers"]["Authorization"] == "Bearer secret-token"
        for call in session.get_calls
    )


def test_read_client_rejects_repository_id_mismatch():
    client = GitHubRESTReadClient(
        StaticToken(), REPO_ID, session=FakeSession(gets=[Response(body={"id": 42})])
    )
    with pytest.raises(GitHubPermanentError):
        client.get_pull_request(REPO, 11)


def test_read_client_parses_paginated_check_runs():
    page2 = f"https://api.github.com/repos/{REPO}/commits/{HEAD}/check-runs?per_page=1&page=2"
    session = FakeSession(
        gets=[
            Response(
                body={
                    "check_runs": [
                        {
                            "name": "server-regression",
                            "head_sha": HEAD,
                            "status": "completed",
                            "conclusion": "success",
                            "app": {"id": 77},
                        }
                    ]
                },
                headers={"Link": f'<{page2}>; rel="next"'},
            ),
            Response(
                body={
                    "check_runs": [
                        {
                            "name": "client-regression",
                            "head_sha": HEAD,
                            "status": "completed",
                            "conclusion": "success",
                            "app": {"id": 77},
                        }
                    ]
                }
            ),
        ]
    )
    client = GitHubRESTReadClient(StaticToken(), REPO_ID, session=session, per_page=1)
    runs = client.list_check_runs(REPO, HEAD)
    assert [run.name for run in runs] == ["server-regression", "client-regression"]
    assert all(run.head_sha == HEAD and run.app_id == 77 for run in runs)
    assert len(session.get_calls) == 2


def test_read_client_rejects_pagination_link_to_foreign_origin():
    session = FakeSession(
        gets=[
            Response(
                body={"check_runs": []},
                headers={"Link": '<https://evil.example/steal>; rel="next"'},
            )
        ]
    )
    client = GitHubRESTReadClient(StaticToken(), REPO_ID, session=session)
    with pytest.raises(GitHubPermanentError):
        client.list_check_runs(REPO, HEAD)


def test_read_client_classifies_rate_limit_and_server_errors():
    client = GitHubRESTReadClient(
        StaticToken(),
        REPO_ID,
        session=FakeSession(
            gets=[Response(403, headers={"X-RateLimit-Remaining": "0"})]
        ),
    )
    with pytest.raises(GitHubRetryableError):
        client.list_check_runs(REPO, HEAD)
    client = GitHubRESTReadClient(
        StaticToken(), REPO_ID, session=FakeSession(gets=[Response(503)])
    )
    with pytest.raises(GitHubRetryableError):
        client.list_check_runs(REPO, HEAD)


def test_read_client_rejects_invalid_sha():
    client = GitHubRESTReadClient(StaticToken(), REPO_ID, session=FakeSession())
    with pytest.raises(ValueError):
        client.list_check_runs(REPO, "not-a-sha")


def test_worker_connects_durable_delivery_to_authoritative_reconciliation(tmp_path):
    from src.github_gate.reconcile import CheckRunSnapshot

    class FakeGitHub:
        def get_pull_request(self, repository, number):
            from src.github_gate.reconcile import PullRequestSnapshot

            return PullRequestSnapshot(
                REPO_ID,
                11,
                "open",
                False,
                "main",
                BASE,
                "feature/issue-2-opposite-roi-check",
                HEAD,
            )

        def list_check_runs(self, repository, head_sha):
            return [
                CheckRunSnapshot("server-regression", HEAD, "completed", "success", 77),
                CheckRunSnapshot("client-regression", HEAD, "completed", "success", 77),
            ]

    policy = GatePolicy(
        REPO,
        REPO_ID,
        11,
        "main",
        "feature/issue-2-opposite-roi-check",
        77,
        ("server-regression", "client-regression"),
    )
    state_store = SQLiteGateStateStore(str(tmp_path / "state.sqlite3"))
    handler = create_reconciliation_handler(FakeGitHub(), state_store, policy)
    inbox = SQLiteWebhookStore(str(tmp_path / "inbox.sqlite3"))
    import hashlib

    inbox.enqueue(
        "delivery-1",
        "pull_request",
        {"action": "synchronize"},
        hashlib.sha256(b"{}").hexdigest(),
    )
    worker = DeliveryWorker(inbox, handler)
    assert worker.run_once() == "processed"
    delivery = inbox.get_delivery("delivery-1")
    assert delivery["status"] == "processed"
    assert delivery["result"]["state"] == "PASS"


def test_live_worker_factory_composes_http_adapter_without_starting_it(
    tmp_path, credentials
):
    policy = GatePolicy(
        REPO,
        REPO_ID,
        11,
        "main",
        "feature/issue-2-opposite-roi-check",
        12345,
        ("server-regression", "client-regression"),
    )
    inbox = SQLiteWebhookStore(str(tmp_path / "factory-inbox.sqlite3"))
    state_store = SQLiteGateStateStore(str(tmp_path / "factory-state.sqlite3"))
    token_session = FakeSession(posts=[token_response()])
    api_session = FakeSession(
        gets=[
            Response(body={"id": REPO_ID}),
            Response(
                body={
                    "number": 11,
                    "state": "open",
                    "merged": False,
                    "base": {"ref": "main", "sha": BASE},
                    "head": {"ref": "feature/issue-2-opposite-roi-check", "sha": HEAD},
                }
            ),
            Response(
                body={
                    "check_runs": [
                        {
                            "name": "server-regression",
                            "head_sha": HEAD,
                            "status": "completed",
                            "conclusion": "success",
                            "app": {"id": 12345},
                        },
                        {
                            "name": "client-regression",
                            "head_sha": HEAD,
                            "status": "completed",
                            "conclusion": "success",
                            "app": {"id": 12345},
                        },
                    ]
                }
            ),
            Response(body={"id": REPO_ID}),
            Response(
                body={
                    "number": 11,
                    "state": "open",
                    "merged": False,
                    "base": {"ref": "main", "sha": BASE},
                    "head": {"ref": "feature/issue-2-opposite-roi-check", "sha": HEAD},
                }
            ),
        ]
    )
    worker = create_github_delivery_worker(
        inbox,
        credentials,
        policy,
        state_store,
        token_session=token_session,
        api_session=api_session,
    )
    import hashlib

    inbox.enqueue(
        "live-adapter-delivery",
        "pull_request",
        {"action": "synchronize"},
        hashlib.sha256(b"{}").hexdigest(),
    )
    assert worker.run_once() == "processed"
    assert inbox.get_delivery("live-adapter-delivery")["result"]["state"] == "PASS"
    assert len(token_session.post_calls) == 1


def test_live_worker_factory_rejects_trusted_app_mismatch(tmp_path, credentials):
    policy = GatePolicy(
        REPO,
        REPO_ID,
        11,
        "main",
        "feature/issue-2-opposite-roi-check",
        999,
        ("server-regression",),
    )
    with pytest.raises(ValueError, match="trusted App ID"):
        create_github_delivery_worker(
            SQLiteWebhookStore(str(tmp_path / "inbox.sqlite3")),
            credentials,
            policy,
            SQLiteGateStateStore(str(tmp_path / "state.sqlite3")),
        )


def test_secondary_rate_limit_403_is_retryable_for_read_client():
    client = GitHubRESTReadClient(
        StaticToken(),
        REPO_ID,
        session=FakeSession(gets=[Response(403, headers={"Retry-After": "30"})]),
    )
    with pytest.raises(GitHubRetryableError):
        client.list_check_runs(REPO, HEAD)


def test_secondary_rate_limit_403_is_retryable_for_token_exchange(credentials):
    provider = GitHubInstallationTokenProvider(
        credentials,
        session=FakeSession(posts=[Response(403, headers={"Retry-After": "30"})]),
    )
    with pytest.raises(GitHubRetryableError):
        provider.get_installation_token(REPO_ID)
