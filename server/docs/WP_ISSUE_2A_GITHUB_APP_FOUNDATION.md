# WP-ISSUE-2A — GitHub App Foundation

## Scope

This module provides the security and identity boundary for the verification-only gate targeting:

- Repository: JasonNguyen1205/feyes
- Repository ID: 1108277770
- Pull request: #11
- Base ref: refs/heads/main
- Head ref: refs/heads/feature/issue-2-opposite-roi-check

The module does not install/register a GitHub App, request permissions, publish Check Runs, merge PRs, change repository policy, or access Production.

## Runtime configuration

Inject these values through the deployment secret/configuration mechanism. Do not commit real values:

| Variable | Purpose |
|---|---|
| FEYES_GITHUB_GATE_REPOSITORY | Exact owner/name |
| FEYES_GITHUB_GATE_REPOSITORY_ID | Immutable GitHub repository ID |
| FEYES_GITHUB_GATE_PULL_REQUEST | Allowlisted PR number (11) |
| FEYES_GITHUB_GATE_BASE_REF | Fully-qualified base branch ref |
| FEYES_GITHUB_GATE_HEAD_REF | Fully-qualified PR head branch ref |
| FEYES_GITHUB_WEBHOOK_SECRET | Random webhook secret, minimum 32 UTF-8 bytes |
| FEYES_GITHUB_APP_ID | GitHub App ID |
| FEYES_GITHUB_APP_INSTALLATION_ID | Installation ID |
| FEYES_GITHUB_APP_PRIVATE_KEY_PEM | PEM private key injected at runtime |

GateConfig and GitHubAppCredentials validate configuration and hide secret values from their generated representations.

## Webhook security

parse_verified_webhook authenticates X-Hub-Signature-256 over the exact raw request body before JSON parsing. It requires X-GitHub-Event and X-GitHub-Delivery, and accepts only pull_request, check_run, and check_suite.

validate_event_scope requires both repository ID and full name to match. Pull-request events must identify PR #11 and the configured base/head refs. Check events must carry an explicit PR association and matching head SHA; otherwise they are rejected for authoritative reconciliation by a later component.

The caller must persist delivery IDs with a uniqueness constraint before asynchronous processing. This module intentionally does not implement persistence or state transitions.

## Installation token boundary

InstallationTokenProvider is a protocol for an injected short-lived token provider. Token minting, JWT signing, API calls, and credential rotation are deferred to a separately reviewed integration component. No App private key or token is included in source code.

## Minimum App permissions

- Metadata: read
- Pull requests: read
- Checks: read/write

No Contents write, Actions write, Administration write, or merge permission is required for this foundation.

## Validation

Run from server/:

    python -m pytest tests/test_github_gate_foundation.py -q
