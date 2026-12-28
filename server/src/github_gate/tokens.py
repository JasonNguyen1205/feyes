"""Credential-provider boundary; token minting is intentionally not implemented here."""

from typing import Protocol


class InstallationTokenProvider(Protocol):
    """Provides short-lived installation tokens without exposing key material to callers."""

    def get_installation_token(self, repository_id: int) -> str:
        """Return a short-lived token scoped to the configured installation/repository."""
        ...
