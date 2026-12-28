import hashlib
import hmac
import json

import pytest

from src.github_gate.config import ConfigurationError, GateConfig, GitHubAppCredentials
from src.github_gate.tokens import InstallationTokenProvider
from src.github_gate.webhook import (
    WebhookAuthenticationError,
    WebhookPayloadError,
    parse_verified_webhook,
    validate_event_scope,
    verify_webhook_signature,
)

SECRET = "test-secret-with-at-least-32-bytes!!"
REPOSITORY = {"id": 1108277770, "full_name": "JasonNguyen1205/feyes"}
HEAD_SHA = "a" * 40
BASE_SHA = "b" * 40


@pytest.fixture
def config():
    return GateConfig(
        "JasonNguyen1205/feyes",
        1108277770,
        11,
        "refs/heads/main",
        "refs/heads/feature/issue-2-opposite-roi-check",
        SECRET,
    )


def signed_headers(body, event="pull_request", delivery="delivery-001"):
    digest = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {
        "X-Hub-Signature-256": "sha256=" + digest,
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": delivery,
    }


def pr_payload(
    number=11, head_ref="feature/issue-2-opposite-roi-check", base_ref="main"
):
    return {
        "repository": dict(REPOSITORY),
        "pull_request": {
            "number": number,
            "base": {"ref": base_ref, "sha": BASE_SHA},
            "head": {"ref": head_ref, "sha": HEAD_SHA},
        },
        "action": "synchronize",
    }


def test_gate_config_loads_expected_pr_scope():
    value = GateConfig.from_env(
        {
            "FEYES_GITHUB_GATE_REPOSITORY": "JasonNguyen1205/feyes",
            "FEYES_GITHUB_GATE_REPOSITORY_ID": "1108277770",
            "FEYES_GITHUB_GATE_PULL_REQUEST": "11",
            "FEYES_GITHUB_GATE_BASE_REF": "refs/heads/main",
            "FEYES_GITHUB_GATE_HEAD_REF": "refs/heads/feature/issue-2-opposite-roi-check",
            "FEYES_GITHUB_WEBHOOK_SECRET": SECRET,
        }
    )
    assert value.pull_request_number == 11
    assert value.repository_id == 1108277770


def test_gate_config_reads_webhook_secret_from_file(tmp_path):
    secret_file = tmp_path / "webhook-secret"
    secret_file.write_text(SECRET, encoding="utf-8")
    env = {
        "FEYES_GITHUB_GATE_REPOSITORY": "JasonNguyen1205/feyes",
        "FEYES_GITHUB_GATE_REPOSITORY_ID": "1108277770",
        "FEYES_GITHUB_GATE_PULL_REQUEST": "11",
        "FEYES_GITHUB_GATE_BASE_REF": "refs/heads/main",
        "FEYES_GITHUB_GATE_HEAD_REF": "refs/heads/feature/issue-2-opposite-roi-check",
        "FEYES_GITHUB_WEBHOOK_SECRET_FILE": str(secret_file),
    }
    assert GateConfig.from_env(env).webhook_secret == SECRET


def test_gate_config_rejects_direct_and_file_secret_together(tmp_path):
    secret_file = tmp_path / "webhook-secret"
    secret_file.write_text(SECRET, encoding="utf-8")
    env = {
        "FEYES_GITHUB_GATE_REPOSITORY": "JasonNguyen1205/feyes",
        "FEYES_GITHUB_GATE_REPOSITORY_ID": "1108277770",
        "FEYES_GITHUB_GATE_PULL_REQUEST": "11",
        "FEYES_GITHUB_GATE_BASE_REF": "refs/heads/main",
        "FEYES_GITHUB_GATE_HEAD_REF": "refs/heads/feature/issue-2-opposite-roi-check",
        "FEYES_GITHUB_WEBHOOK_SECRET": SECRET,
        "FEYES_GITHUB_WEBHOOK_SECRET_FILE": str(secret_file),
    }
    with pytest.raises(ConfigurationError, match="not both"):
        GateConfig.from_env(env)


def test_gate_config_rejects_missing_or_invalid_scope():
    with pytest.raises(ConfigurationError):
        GateConfig.from_env({})
    with pytest.raises(ConfigurationError):
        GateConfig(
            "JasonNguyen1205/feyes",
            0,
            11,
            "refs/heads/main",
            "refs/heads/feature/x",
            SECRET,
        )
    with pytest.raises(ConfigurationError):
        GateConfig(
            "JasonNguyen1205/feyes",
            1108277770,
            11,
            "main",
            "refs/heads/feature/x",
            SECRET,
        )
    with pytest.raises(ConfigurationError):
        GateConfig(
            "JasonNguyen1205/feyes",
            1108277770,
            11,
            "refs/heads/main",
            "refs/heads/feature/x",
            "short",
        )


def test_secret_values_are_not_exposed_in_repr(config):
    assert SECRET not in repr(config)
    private_key = (
        "-----BEGIN PRIVATE KEY-----\\nsecret-material\\n-----END PRIVATE KEY-----"
    )
    credentials = GitHubAppCredentials(123, 456, private_key)
    assert "secret-material" not in repr(credentials)


def test_valid_signature_uses_exact_raw_body():
    body = b'{"action":"opened"}'
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert verify_webhook_signature(body, signature, SECRET)
    assert not verify_webhook_signature(body + b" ", signature, SECRET)


@pytest.mark.parametrize(
    "signature", ["", "sha1=" + "a" * 40, "sha256=bad", "sha256=" + "A" * 64]
)
def test_invalid_signature_is_rejected(signature):
    assert not verify_webhook_signature(b"{}", signature, SECRET)


def test_signature_is_verified_before_json_parsing():
    with pytest.raises(WebhookAuthenticationError):
        parse_verified_webhook(
            b"not-json",
            {"X-GitHub-Event": "pull_request", "X-GitHub-Delivery": "delivery-001"},
            SECRET,
        )


def test_authenticated_webhook_parses_case_insensitive_headers():
    body = json.dumps(pr_payload()).encode()
    headers = {key.lower(): value for key, value in signed_headers(body).items()}
    event = parse_verified_webhook(body, headers, SECRET)
    assert event.event_name == "pull_request"
    assert event.delivery_id == "delivery-001"


def test_missing_delivery_or_event_header_is_rejected():
    body = b"{}"
    headers = signed_headers(body)
    headers.pop("X-GitHub-Delivery")
    with pytest.raises(WebhookPayloadError):
        parse_verified_webhook(body, headers, SECRET)


def test_unsupported_event_is_rejected():
    body = b"{}"
    with pytest.raises(WebhookPayloadError):
        parse_verified_webhook(body, signed_headers(body, event="issues"), SECRET)


def test_scope_accepts_only_configured_pr_and_repository(config):
    result = validate_event_scope("pull_request", pr_payload(), config)
    assert result.accepted
    assert result.pull_request_number == 11
    assert result.head_sha == HEAD_SHA


def test_scope_rejects_other_pr(config):
    result = validate_event_scope("pull_request", pr_payload(number=12), config)
    assert not result.accepted
    assert "outside" in result.reason


def test_scope_rejects_repository_id_or_name_mismatch(config):
    payload = pr_payload()
    payload["repository"]["id"] += 1
    assert not validate_event_scope("pull_request", payload, config).accepted
    payload = pr_payload()
    payload["repository"]["full_name"] = "someone-else/feyes"
    assert not validate_event_scope("pull_request", payload, config).accepted


def test_scope_rejects_wrong_base_or_head_ref(config):
    assert not validate_event_scope(
        "pull_request", pr_payload(base_ref="develop"), config
    ).accepted
    assert not validate_event_scope(
        "pull_request", pr_payload(head_ref="feature/other"), config
    ).accepted


def test_check_run_requires_matching_pr_association_and_sha(config):
    payload = {
        "repository": dict(REPOSITORY),
        "check_run": {
            "head_sha": HEAD_SHA,
            "pull_requests": [
                {
                    "number": 11,
                    "base": {"ref": "main"},
                    "head": {
                        "ref": "feature/issue-2-opposite-roi-check",
                        "sha": HEAD_SHA,
                    },
                }
            ],
        },
    }
    result = validate_event_scope("check_run", payload, config)
    assert result.accepted
    assert result.head_sha == HEAD_SHA


def test_check_event_without_pr_association_requires_reconciliation(config):
    payload = {
        "repository": dict(REPOSITORY),
        "check_run": {"head_sha": HEAD_SHA, "pull_requests": []},
    }
    result = validate_event_scope("check_run", payload, config)
    assert result.accepted
    assert result.requires_reconciliation
    assert result.head_sha == HEAD_SHA
    assert "reconciliation" in result.reason


def test_check_event_rejects_sha_mismatch(config):
    payload = {
        "repository": dict(REPOSITORY),
        "check_run": {
            "head_sha": "c" * 40,
            "pull_requests": [
                {
                    "number": 11,
                    "base": {"ref": "main"},
                    "head": {
                        "ref": "feature/issue-2-opposite-roi-check",
                        "sha": HEAD_SHA,
                    },
                }
            ],
        },
    }
    assert not validate_event_scope("check_run", payload, config).accepted


def test_installation_token_provider_is_an_injectable_protocol():
    class FakeTokenProvider:
        def get_installation_token(self, repository_id):
            return "short-lived-test-token" if repository_id == 1108277770 else ""

    provider: InstallationTokenProvider = FakeTokenProvider()
    assert provider.get_installation_token(1108277770) == "short-lived-test-token"
    assert provider.get_installation_token(1) == ""


def test_github_app_credentials_are_loaded_without_exposing_private_key():
    private_key = (
        "-----BEGIN PRIVATE KEY-----\\nsynthetic-test-key\\n-----END PRIVATE KEY-----"
    )
    credentials = GitHubAppCredentials.from_env(
        {
            "FEYES_GITHUB_APP_ID": "123",
            "FEYES_GITHUB_APP_INSTALLATION_ID": "456",
            "FEYES_GITHUB_APP_PRIVATE_KEY_PEM": private_key,
        }
    )
    assert credentials.app_id == 123
    assert credentials.installation_id == 456
    assert "synthetic-test-key" not in repr(credentials)


def test_github_app_credentials_read_private_key_from_file(tmp_path):
    private_key = "-----BEGIN PRIVATE KEY-----\\nsynthetic-test-key\\n-----END PRIVATE KEY-----"
    key_file = tmp_path / "app-private-key.pem"
    key_file.write_text(private_key, encoding="utf-8")
    credentials = GitHubAppCredentials.from_env(
        {
            "FEYES_GITHUB_APP_ID": "123",
            "FEYES_GITHUB_APP_INSTALLATION_ID": "456",
            "FEYES_GITHUB_APP_PRIVATE_KEY_PEM_FILE": str(key_file),
        }
    )
    assert credentials.private_key_pem == private_key
    assert "synthetic-test-key" not in repr(credentials)


def test_github_app_credentials_reject_missing_values():
    with pytest.raises(ConfigurationError):
        GitHubAppCredentials.from_env({})


def test_signature_rejects_short_secret():
    body = b"{}"
    signature = "sha256=" + hmac.new(b"short", body, hashlib.sha256).hexdigest()
    assert not verify_webhook_signature(body, signature, "short")


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {"repository": None},
        {"repository": {"id": 1108277770, "full_name": []}},
    ],
)
def test_scope_validator_rejects_malformed_payload_shapes(config, payload):
    result = validate_event_scope("pull_request", payload, config)
    assert not result.accepted


@pytest.mark.parametrize(
    "pr",
    [
        {
            "number": 11,
            "base": "main",
            "head": {"ref": "feature/issue-2-opposite-roi-check", "sha": HEAD_SHA},
        },
        {"number": 11, "base": {"ref": "main"}, "head": None},
        {
            "number": True,
            "base": {"ref": "main"},
            "head": {"ref": "feature/issue-2-opposite-roi-check", "sha": HEAD_SHA},
        },
        {
            "number": 11,
            "base": {"ref": "main"},
            "head": {"ref": "feature/issue-2-opposite-roi-check", "sha": "not-a-sha"},
        },
    ],
)
def test_scope_validator_rejects_malformed_pr_identity(config, pr):
    result = validate_event_scope(
        "pull_request", {"repository": dict(REPOSITORY), "pull_request": pr}, config
    )
    assert not result.accepted


def test_check_suite_requires_matching_pr_association_and_sha(config):
    payload = {
        "repository": dict(REPOSITORY),
        "check_suite": {
            "head_sha": HEAD_SHA,
            "pull_requests": [
                {
                    "number": 11,
                    "base": {"ref": "main"},
                    "head": {
                        "ref": "feature/issue-2-opposite-roi-check",
                        "sha": HEAD_SHA,
                    },
                }
            ],
        },
    }
    result = validate_event_scope("check_suite", payload, config)
    assert result.accepted
    assert result.head_sha == HEAD_SHA


def test_config_rejects_wrong_runtime_types():
    with pytest.raises(ConfigurationError):
        GateConfig(
            "JasonNguyen1205/feyes",
            "1108277770",
            11,
            "refs/heads/main",
            "refs/heads/feature/issue-2-opposite-roi-check",
            SECRET,
        )
    with pytest.raises(ConfigurationError):
        GateConfig(
            "JasonNguyen1205/feyes",
            1108277770,
            11,
            "refs/heads/main",
            "refs/heads/feature/issue-2-opposite-roi-check",
            None,
        )
    with pytest.raises(ConfigurationError):
        GitHubAppCredentials(
            "123", 456, "-----BEGIN PRIVATE KEY-----key-----END PRIVATE KEY-----"
        )
