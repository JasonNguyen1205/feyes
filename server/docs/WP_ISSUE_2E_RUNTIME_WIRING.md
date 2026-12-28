# WP-ISSUE-2E — Optional GitHub gate runtime wiring

## Behavior
The Visual AOI host starts the GitHub PR gate only when `FEYES_GITHUB_GATE_ENABLED` is explicitly set to `true`, `1`, `yes`, or `on`. Missing or false means no blueprint registration, no database initialization, no worker thread, and no impact on ordinary AOI startup. When enabled, incomplete or unsafe configuration fails startup rather than silently exposing a partially configured webhook.

The worker polls the durable inbox in a daemon thread. Idle polling is interruptible; host shutdown signals the worker and joins it with a bounded timeout. In Flask debug-reloader mode, only the reloader child starts the integration.

## Required environment
- `FEYES_GITHUB_GATE_ENABLED=true`
- `FEYES_GITHUB_GATE_REPOSITORY` — owner/name
- `FEYES_GITHUB_GATE_REPOSITORY_ID` — numeric repository ID
- `FEYES_GITHUB_GATE_PULL_REQUEST` — PR number
- `FEYES_GITHUB_GATE_BASE_REF` — fully qualified `refs/heads/...`
- `FEYES_GITHUB_GATE_HEAD_REF` — fully qualified `refs/heads/...`
- `FEYES_GITHUB_WEBHOOK_SECRET` — at least 32 UTF-8 bytes
- `FEYES_GITHUB_APP_ID`
- `FEYES_GITHUB_APP_INSTALLATION_ID`
- `FEYES_GITHUB_APP_PRIVATE_KEY_PEM` — injected secret, never commit
- `FEYES_GITHUB_GATE_REQUIRED_CHECKS` — comma-separated exact check names
- `FEYES_GITHUB_GATE_DATA_DIR` — existing directory with no group/other access (mode 0700 recommended)

Two SQLite databases are created in the configured directory: `github_webhook_inbox.sqlite3` and `github_gate_state.sqlite3`. Database files are chmod 0600 by their stores. The runtime does not create the parent directory.

## Deployment boundary
This change does not enable the feature in Docker Compose, provision secrets, install or configure a GitHub App, change GitHub permissions, contact GitHub during tests, publish Check Runs, change branch protection, or restart Production. Configure the environment and enable the integration only in an explicitly approved non-production deployment after App setup.
