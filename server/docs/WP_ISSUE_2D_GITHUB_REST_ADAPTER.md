# WP-ISSUE-2D — GitHub REST read-only adapter

## Components
- create_app_jwt: RS256 JWT with iss=App ID, iat=now-60, exp=now+540.
- GitHubInstallationTokenProvider: exchanges the App JWT for an installation token scoped to one repository ID, requests only checks:read and pull_requests:read, and caches tokens with an expiry safety margin.
- GitHubRESTReadClient: verifies the repository numeric ID, fetches the PR snapshot, and reads paginated Check Runs for the exact commit SHA. Pagination is restricted to the configured API origin and repository path.
- WebhookReconciliationHandler: worker callback that treats delivery payloads only as triggers and returns the authoritative reconciler result. Authentication/configuration and permanent API failures are dead-lettered; transient transport, rate-limit and server errors use the inbox retry policy.

## Runtime wiring
Use create_github_delivery_worker(inbox, credentials, policy, state_store, ...) to compose the real GitHub REST adapter and durable inbox worker. The factory returns an unstarted worker; the host application owns lifecycle and scheduling. It also verifies that the trusted Check Run App ID matches the configured GitHub App ID. This package does not register the webhook blueprint, start a worker thread, create runtime directories, or load secrets implicitly.

## Environment / secret handling
The existing GitHubAppCredentials.from_env expects:
- FEYES_GITHUB_APP_ID
- FEYES_GITHUB_APP_INSTALLATION_ID
- FEYES_GITHUB_APP_PRIVATE_KEY_PEM

Private key values are injected at runtime and excluded from repr. Do not put PEM material in Git, logs, issue text, or test fixtures. Tests generate ephemeral in-memory RSA keys.

## GitHub App permissions
The installation-token request is repository-scoped and asks only for:
- Pull requests: read
- Checks: read
Repository metadata read is required for numeric repository identity verification and is an implicit baseline permission for GitHub Apps.

## Failure behavior
- Network errors, HTTP 429, rate limit exhaustion, and HTTP 5xx: GitHubRetryableError, handled by bounded inbox retry.
- Invalid scope, malformed responses, missing resources, and non-rate-limit 401/403: non-retryable authentication/permanent errors; worker marks the delivery dead.
- Tokens are never included in exception text or logs.
- All requests use bounded connect/read timeouts.
- Check Runs are paginated up to a configured maximum; exceeding it fails retryably rather than silently evaluating a partial result.

## Validation boundary
All HTTP calls in tests use injected fake sessions. No live GitHub API calls, App installation, credential provisioning, permission changes, Check Run writes, branch rules, or merge enforcement occur.
