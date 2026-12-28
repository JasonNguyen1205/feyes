"""Security and scope primitives for the FEYES PR-specific GitHub App gate."""

from .config import GateConfig, GitHubAppCredentials
from .tokens import InstallationTokenProvider
from .webhook import (
    ScopeValidation,
    VerifiedWebhook,
    parse_verified_webhook,
    validate_event_scope,
    verify_webhook_signature,
)

__all__ = [
    "GateConfig",
    "GitHubAppCredentials",
    "InstallationTokenProvider",
    "ScopeValidation",
    "VerifiedWebhook",
    "parse_verified_webhook",
    "validate_event_scope",
    "verify_webhook_signature",
]
from .endpoint import create_webhook_blueprint
from .inbox import (
    DeliveryWorker,
    EnqueueResult,
    PermanentDeliveryError,
    SQLiteWebhookStore,
    WebhookDelivery,
)

__all__ += [
    "DeliveryWorker",
    "EnqueueResult",
    "PermanentDeliveryError",
    "SQLiteWebhookStore",
    "WebhookDelivery",
    "create_webhook_blueprint",
]
from .reconcile import (
    AuthoritativeReconciler,
    CheckRunSnapshot,
    GatePolicy,
    GateState,
    GitHubReadClient,
    PullRequestSnapshot,
    SQLiteGateStateStore,
)

__all__ += [
    "AuthoritativeReconciler",
    "CheckRunSnapshot",
    "GatePolicy",
    "GateState",
    "GitHubReadClient",
    "PullRequestSnapshot",
    "SQLiteGateStateStore",
]
from .github_client import GitHubRESTReadClient
from .integration import (
    WebhookReconciliationHandler,
    create_github_delivery_worker,
    create_reconciliation_handler,
)
from .tokens import (
    GitHubAuthenticationError,
    GitHubInstallationTokenProvider,
    GitHubPermanentError,
    GitHubRetryableError,
    create_app_jwt,
)

__all__ += [
    "GitHubAuthenticationError",
    "GitHubInstallationTokenProvider",
    "GitHubPermanentError",
    "GitHubRESTReadClient",
    "GitHubRetryableError",
    "WebhookReconciliationHandler",
    "create_app_jwt",
    "create_reconciliation_handler",
]

__all__ += ["create_github_delivery_worker"]
