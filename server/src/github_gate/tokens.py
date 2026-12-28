"""GitHub App JWT signing and repository-scoped installation token caching."""

from __future__ import annotations

import base64
import json
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Protocol

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from .config import GitHubAppCredentials


class InstallationTokenProvider(Protocol):
    """Provides short-lived installation tokens without exposing key material."""

    def get_installation_token(self, repository_id: int) -> str: ...


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def create_app_jwt(credentials: GitHubAppCredentials, *, now: int | None = None) -> str:
    """Create a short-lived RS256 JWT for GitHub App authentication."""
    issued = int(time.time()) if now is None else int(now)
    header = _b64url(
        json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode()
    )
    claims = _b64url(
        json.dumps(
            {"iat": issued - 60, "exp": issued + 540, "iss": str(credentials.app_id)},
            separators=(",", ":"),
        ).encode()
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    private_key = serialization.load_pem_private_key(
        credentials.private_key_pem.encode(), password=None
    )
    signature = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{claims}.{_b64url(signature)}"


class GitHubAuthenticationError(RuntimeError):
    """GitHub rejected App authentication or installation scope."""


class GitHubRetryableError(RuntimeError):
    """GitHub request can be retried (network, rate limit, or server failure)."""


class GitHubPermanentError(RuntimeError):
    """GitHub request is invalid or the target resource is unavailable."""


class GitHubInstallationTokenProvider:
    """Thread-safe token cache; requests are restricted to a configured installation."""

    def __init__(
        self,
        credentials: GitHubAppCredentials,
        *,
        session: requests.Session | None = None,
        api_url: str = "https://api.github.com",
        timeout: tuple[float, float] = (3.05, 10.0),
        clock: Callable[[], float] = time.time,
        refresh_skew_seconds: int = 120,
    ) -> None:
        self.credentials = credentials
        self.session = session or requests.Session()
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout
        self.clock = clock
        self.refresh_skew_seconds = refresh_skew_seconds
        self._lock = threading.Lock()
        self._cache: dict[int, tuple[str, float]] = {}

    def get_installation_token(self, repository_id: int) -> str:
        if (
            isinstance(repository_id, bool)
            or not isinstance(repository_id, int)
            or repository_id <= 0
        ):
            raise ValueError("repository_id must be a positive integer")
        now = self.clock()
        cached = self._cache.get(repository_id)
        if cached and cached[1] - self.refresh_skew_seconds > now:
            return cached[0]
        with self._lock:
            now = self.clock()
            cached = self._cache.get(repository_id)
            if cached and cached[1] - self.refresh_skew_seconds > now:
                return cached[0]
            jwt = create_app_jwt(self.credentials, now=int(now))
            url = f"{self.api_url}/app/installations/{self.credentials.installation_id}/access_tokens"
            try:
                response = self.session.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {jwt}",
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28",
                    },
                    json={
                        "repository_ids": [repository_id],
                        "permissions": {"checks": "read", "pull_requests": "read"},
                    },
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise GitHubRetryableError(
                    "GitHub installation-token request failed"
                ) from exc
            if response.status_code == 403 and (
                response.headers.get("X-RateLimit-Remaining") == "0"
                or response.headers.get("Retry-After")
            ):
                raise GitHubRetryableError(
                    "GitHub installation-token rate limit reached"
                )
            if response.status_code in (401, 403):
                raise GitHubAuthenticationError(
                    f"GitHub App installation authentication failed ({response.status_code})"
                )
            if response.status_code == 429 or response.status_code >= 500:
                raise GitHubRetryableError(
                    f"GitHub installation-token API returned {response.status_code}"
                )
            if response.status_code not in (200, 201):
                raise GitHubPermanentError(
                    f"GitHub installation-token API returned {response.status_code}"
                )
            try:
                body = response.json()
                token = body["token"]
                expires_at = datetime.fromisoformat(body["expires_at"]).timestamp()
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                raise GitHubPermanentError(
                    "GitHub returned an invalid installation-token response"
                ) from exc
            if (
                not isinstance(token, str)
                or not token
                or expires_at <= now + self.refresh_skew_seconds
            ):
                raise GitHubPermanentError(
                    "GitHub returned an expired or invalid installation token"
                )
            self._cache[repository_id] = (token, expires_at)
            return token
