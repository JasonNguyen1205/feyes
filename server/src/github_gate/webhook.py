"""GitHub webhook authentication, parsing and PR #11 scope validation."""

from dataclasses import dataclass
import hashlib
import hmac
import json
import re
from typing import Any, Mapping, Optional, Tuple

from .config import GateConfig

_SIGNATURE_PATTERN = re.compile(r"^sha256=[0-9a-f]{64}$")
_ALLOWED_EVENTS = frozenset({"pull_request", "check_run", "check_suite"})


class WebhookAuthenticationError(ValueError):
    """Raised when a webhook is not authenticated."""


class WebhookPayloadError(ValueError):
    """Raised when an authenticated webhook payload is malformed."""


@dataclass(frozen=True)
class VerifiedWebhook:
    event_name: str
    delivery_id: str
    payload: Mapping[str, Any]


@dataclass(frozen=True)
class ScopeValidation:
    accepted: bool
    reason: str
    pull_request_number: Optional[int] = None
    head_sha: Optional[str] = None
    requires_reconciliation: bool = False


def verify_webhook_signature(raw_body: bytes, signature: str, secret: str) -> bool:
    """Verify X-Hub-Signature-256 over the exact raw request bytes."""
    if (
        not isinstance(raw_body, bytes)
        or not isinstance(signature, str)
        or not isinstance(secret, str)
    ):
        return False
    if len(secret.encode("utf-8")) < 32 or not _SIGNATURE_PATTERN.fullmatch(signature):
        return False
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest("sha256=" + digest, signature)


def _header(headers: Mapping[str, str], name: str) -> Optional[str]:
    wanted = name.lower()
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == wanted and isinstance(value, str):
            return value
    return None


def parse_verified_webhook(
    raw_body: bytes, headers: Mapping[str, str], secret: str
) -> VerifiedWebhook:
    """Authenticate before decoding or parsing untrusted JSON."""
    signature = _header(headers, "X-Hub-Signature-256")
    if not signature or not verify_webhook_signature(raw_body, signature, secret):
        raise WebhookAuthenticationError("invalid or missing GitHub webhook signature")
    event_name = _header(headers, "X-GitHub-Event")
    delivery_id = _header(headers, "X-GitHub-Delivery")
    if not event_name or not delivery_id or not delivery_id.strip():
        raise WebhookPayloadError("missing required GitHub webhook headers")
    if event_name not in _ALLOWED_EVENTS:
        raise WebhookPayloadError("unsupported GitHub webhook event")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WebhookPayloadError("webhook body must be valid UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise WebhookPayloadError("webhook JSON root must be an object")
    return VerifiedWebhook(
        event_name=event_name, delivery_id=delivery_id, payload=payload
    )


def _repository_matches(repository: Any, config: GateConfig) -> bool:
    if not isinstance(repository, dict):
        return False
    repository_id = repository.get("id")
    if isinstance(repository_id, bool) or not isinstance(repository_id, int):
        return False
    full_name = repository.get("full_name")
    return (
        repository_id == config.repository_id
        and isinstance(full_name, str)
        and full_name.lower() == config.repository_full_name.lower()
    )


def _pull_request_matches(
    pr: Any, config: GateConfig
) -> Tuple[bool, Optional[str], str]:
    if not isinstance(pr, dict):
        return False, None, "pull request payload is missing"
    number = pr.get("number")
    if isinstance(number, bool) or not isinstance(number, int):
        return False, None, "pull request number is missing or invalid"
    if number != config.pull_request_number:
        return False, None, "pull request is outside the configured allowlist"

    base = pr.get("base")
    head = pr.get("head")
    if not isinstance(base, dict) or not isinstance(head, dict):
        return False, None, "pull request base/head identity is missing"
    base_ref = base.get("ref")
    head_ref = head.get("ref")
    if not isinstance(base_ref, str) or "refs/heads/" + base_ref != config.base_ref:
        return False, None, "pull request base ref does not match configured base"
    if not isinstance(head_ref, str) or "refs/heads/" + head_ref != config.head_ref:
        return False, None, "pull request head ref does not match configured head"
    head_sha = head.get("sha")
    if not isinstance(head_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", head_sha):
        return False, None, "pull request head SHA is missing or malformed"
    return True, head_sha, "pull request identity matches configured scope"


def validate_event_scope(
    event_name: str, payload: Mapping[str, Any], config: GateConfig
) -> ScopeValidation:
    """Reject events outside PR #11; check events require explicit PR association."""
    if not isinstance(event_name, str) or event_name not in _ALLOWED_EVENTS:
        return ScopeValidation(False, "unsupported event")
    if not isinstance(payload, dict):
        return ScopeValidation(False, "webhook payload must be an object")
    if not _repository_matches(payload.get("repository"), config):
        return ScopeValidation(
            False, "repository identity does not match configured repository"
        )
    if event_name == "pull_request":
        valid, head_sha, reason = _pull_request_matches(
            payload.get("pull_request"), config
        )
        return ScopeValidation(
            valid, reason, config.pull_request_number if valid else None, head_sha
        )

    check_key = "check_run" if event_name == "check_run" else "check_suite"
    check_payload = payload.get(check_key)
    if not isinstance(check_payload, dict):
        return ScopeValidation(False, "check payload is missing")
    check_sha = check_payload.get("head_sha")
    if not isinstance(check_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", check_sha):
        return ScopeValidation(False, "check event head SHA is missing or malformed")
    associated_prs = check_payload.get("pull_requests")
    if not isinstance(associated_prs, list) or not associated_prs:
        # Repository-scoped candidate only. The worker MUST fetch PR #11 and
        # verify its current head SHA equals this check SHA before using it.
        return ScopeValidation(
            True,
            "check event has no PR association; authoritative reconciliation required",
            config.pull_request_number,
            check_sha,
            True,
        )

    matches = []
    for pr in associated_prs:
        valid, head_sha, _ = _pull_request_matches(pr, config)
        if valid:
            matches.append(head_sha)
    if not matches:
        return ScopeValidation(
            False, "check event is not associated with configured PR"
        )
    if any(sha != check_sha for sha in matches):
        return ScopeValidation(
            False, "check event SHA conflicts with associated PR head SHA"
        )
    return ScopeValidation(
        True,
        "check event is associated with configured PR",
        config.pull_request_number,
        check_sha,
    )
