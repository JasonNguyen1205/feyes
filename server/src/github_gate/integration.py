"""Composition helpers connecting the durable webhook worker to live read adapters."""

from __future__ import annotations

from typing import Any

from .config import GitHubAppCredentials
from .github_client import GitHubRESTReadClient
from .inbox import (
    DeliveryWorker,
    PermanentDeliveryError,
    SQLiteWebhookStore,
    WebhookDelivery,
)
from .reconcile import AuthoritativeReconciler, GatePolicy, SQLiteGateStateStore
from .tokens import (
    GitHubAuthenticationError,
    GitHubInstallationTokenProvider,
    GitHubPermanentError,
)


class WebhookReconciliationHandler:
    """Treat any accepted delivery as a wake-up signal; reconcile current GitHub state."""

    def __init__(self, reconciler: AuthoritativeReconciler) -> None:
        self.reconciler = reconciler

    def __call__(self, delivery: WebhookDelivery) -> dict[str, Any]:
        try:
            state = self.reconciler.reconcile()
        except (GitHubAuthenticationError, GitHubPermanentError) as exc:
            raise PermanentDeliveryError(str(exc)) from exc
        return {
            "delivery_id": delivery.delivery_id,
            "event_name": delivery.event_name,
            "state": state.state,
            "version": state.version,
            "head_sha": state.head_sha,
            "base_sha": state.base_sha,
            "reason": state.reason,
        }


def create_reconciliation_handler(
    client, store: SQLiteGateStateStore, policy: GatePolicy
):
    """Build the worker callback without registering or starting a background worker."""
    return WebhookReconciliationHandler(AuthoritativeReconciler(client, store, policy))


def create_github_delivery_worker(
    inbox: SQLiteWebhookStore,
    credentials: GitHubAppCredentials,
    policy: GatePolicy,
    state_store: SQLiteGateStateStore,
    *,
    token_session=None,
    api_session=None,
    api_url: str = "https://api.github.com",
    timeout: tuple[float, float] = (3.05, 10.0),
    max_attempts: int = 8,
    lease_seconds: int = 60,
) -> DeliveryWorker:
    """Compose the read-only GitHub adapter and return an unstarted worker."""
    if credentials.app_id != policy.trusted_app_id:
        raise ValueError("trusted App ID must match GitHub App credentials")
    token_provider = GitHubInstallationTokenProvider(
        credentials, session=token_session, api_url=api_url, timeout=timeout
    )
    client = GitHubRESTReadClient(
        token_provider,
        policy.repository_id,
        session=api_session,
        api_url=api_url,
        timeout=timeout,
    )
    handler = create_reconciliation_handler(client, state_store, policy)
    return DeliveryWorker(
        inbox, handler, max_attempts=max_attempts, lease_seconds=lease_seconds
    )
