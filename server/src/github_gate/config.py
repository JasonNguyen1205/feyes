"""Validated, immutable configuration for the PR-specific GitHub gate."""

from dataclasses import dataclass, field
import os
import re
from pathlib import Path
from typing import Mapping, Optional

_REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_REF_PATTERN = re.compile(r"^refs/heads/[A-Za-z0-9._/-]+$")


class ConfigurationError(ValueError):
    """Raised when required gate configuration is missing or invalid."""


def _secret_from_env(env: Mapping[str, str], name: str) -> str:
    """Read a secret from a direct value or a *_FILE path, never both."""
    direct = env.get(name)
    file_name = env.get(f"{name}_FILE")
    if direct and file_name:
        raise ConfigurationError(f"configure either {name} or {name}_FILE, not both")
    if file_name:
        try:
            value = Path(file_name).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise ConfigurationError(f"unable to read {name}_FILE") from exc
        return value.rstrip("\r\n")
    return direct or ""


@dataclass(frozen=True)
class GateConfig:
    repository_full_name: str
    repository_id: int
    pull_request_number: int
    base_ref: str
    head_ref: str
    webhook_secret: str = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(
            self.repository_full_name, str
        ) or not _REPOSITORY_PATTERN.fullmatch(self.repository_full_name):
            raise ConfigurationError("repository_full_name must use owner/name format")
        if (
            isinstance(self.repository_id, bool)
            or not isinstance(self.repository_id, int)
            or self.repository_id <= 0
        ):
            raise ConfigurationError("repository_id must be a positive integer")
        if (
            isinstance(self.pull_request_number, bool)
            or not isinstance(self.pull_request_number, int)
            or self.pull_request_number <= 0
        ):
            raise ConfigurationError("pull_request_number must be a positive integer")
        if not isinstance(self.base_ref, str) or not _REF_PATTERN.fullmatch(
            self.base_ref
        ):
            raise ConfigurationError("base_ref must be a fully-qualified branch ref")
        if not isinstance(self.head_ref, str) or not _REF_PATTERN.fullmatch(
            self.head_ref
        ):
            raise ConfigurationError("head_ref must be a fully-qualified branch ref")
        if self.base_ref == self.head_ref:
            raise ConfigurationError("base_ref and head_ref must be different")
        if (
            not isinstance(self.webhook_secret, str)
            or len(self.webhook_secret.encode("utf-8")) < 32
        ):
            raise ConfigurationError(
                "webhook secret must contain at least 32 UTF-8 bytes"
            )

    @classmethod
    def from_env(cls, environ: Optional[Mapping[str, str]] = None) -> "GateConfig":
        env = os.environ if environ is None else environ
        required = (
            "FEYES_GITHUB_GATE_REPOSITORY",
            "FEYES_GITHUB_GATE_REPOSITORY_ID",
            "FEYES_GITHUB_GATE_PULL_REQUEST",
            "FEYES_GITHUB_GATE_BASE_REF",
            "FEYES_GITHUB_GATE_HEAD_REF",
            "FEYES_GITHUB_WEBHOOK_SECRET",
        )
        values = {
            name: (
                _secret_from_env(env, name)
                if name == "FEYES_GITHUB_WEBHOOK_SECRET"
                else env.get(name, "")
            )
            for name in required
        }
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise ConfigurationError(
                "missing required environment variables: " + ", ".join(missing)
            )
        try:
            repository_id = int(env["FEYES_GITHUB_GATE_REPOSITORY_ID"])
            pull_request_number = int(env["FEYES_GITHUB_GATE_PULL_REQUEST"])
        except (TypeError, ValueError) as exc:
            raise ConfigurationError(
                "repository ID and pull request number must be integers"
            ) from exc
        return cls(
            repository_full_name=env["FEYES_GITHUB_GATE_REPOSITORY"],
            repository_id=repository_id,
            pull_request_number=pull_request_number,
            base_ref=env["FEYES_GITHUB_GATE_BASE_REF"],
            head_ref=env["FEYES_GITHUB_GATE_HEAD_REF"],
            webhook_secret=values["FEYES_GITHUB_WEBHOOK_SECRET"],
        )


@dataclass(frozen=True)
class GitHubAppCredentials:
    """App credential metadata injected at runtime; never commit credential values."""

    app_id: int
    installation_id: int
    private_key_pem: str = field(repr=False)

    def __post_init__(self) -> None:
        if (
            isinstance(self.app_id, bool)
            or not isinstance(self.app_id, int)
            or self.app_id <= 0
        ):
            raise ConfigurationError("GitHub App ID must be a positive integer")
        if (
            isinstance(self.installation_id, bool)
            or not isinstance(self.installation_id, int)
            or self.installation_id <= 0
        ):
            raise ConfigurationError(
                "GitHub App installation ID must be a positive integer"
            )
        if (
            not isinstance(self.private_key_pem, str)
            or "-----BEGIN" not in self.private_key_pem
            or "PRIVATE KEY-----" not in self.private_key_pem
        ):
            raise ConfigurationError("GitHub App private key must be PEM content")

    @classmethod
    def from_env(
        cls, environ: Optional[Mapping[str, str]] = None
    ) -> "GitHubAppCredentials":
        env = os.environ if environ is None else environ
        required = (
            "FEYES_GITHUB_APP_ID",
            "FEYES_GITHUB_APP_INSTALLATION_ID",
            "FEYES_GITHUB_APP_PRIVATE_KEY_PEM",
        )
        values = {
            name: (
                _secret_from_env(env, name)
                if name.endswith("PRIVATE_KEY_PEM")
                else env.get(name, "")
            )
            for name in required
        }
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise ConfigurationError(
                "missing GitHub App credential variables: " + ", ".join(missing)
            )
        try:
            app_id = int(env["FEYES_GITHUB_APP_ID"])
            installation_id = int(env["FEYES_GITHUB_APP_INSTALLATION_ID"])
        except (TypeError, ValueError) as exc:
            raise ConfigurationError("GitHub App IDs must be integers") from exc
        return cls(
            app_id=app_id,
            installation_id=installation_id,
            private_key_pem=values["FEYES_GITHUB_APP_PRIVATE_KEY_PEM"],
        )
