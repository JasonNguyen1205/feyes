# WP-ISSUE-2G — DEV secret injection and preflight

## Current target and guardrails

The inspected DEV target is FVN-ML-001, with the existing Docker Compose service visual-aoi-server in server/docker-compose.yml. The live container was healthy at inspection time. This work does not edit the canonical Compose file, rebuild or restart that container, or change Production.

The gate remains disabled unless FEYES_GITHUB_GATE_ENABLED is explicitly true. Do not provision an App, change App permissions, or enable the runtime as part of this preparation.

## Secret delivery

The runtime accepts either the original direct secret variable or a file reference:

- FEYES_GITHUB_WEBHOOK_SECRET_FILE
- FEYES_GITHUB_APP_PRIVATE_KEY_PEM_FILE

Do not set both the direct and _FILE form for the same secret. The file contents are read as UTF-8; one trailing newline is removed. The values are never included in dataclass representations or preflight output.

For Docker Compose DEV, use a separate, untracked override file and Docker Compose file-backed secrets. Keep the source files in a host-only directory under server/ with mode 0700; set each secret file to 0600. Do not add private key or webhook-secret files to the repository, image build context, or GitHub. The override should mount the files as /run/secrets/feyes_github_webhook_secret and /run/secrets/feyes_github_app_private_key, then set the corresponding *_FILE variables to those mount paths. Put non-secret allowlist values in a separate local environment file with mode 0600. Keep the override and local environment file untracked. Docker Compose file-backed secrets are a local mounting mechanism here, not an encrypted secret store; host filesystem access must remain restricted.

Mount a pre-created host directory for FEYES_GITHUB_GATE_DATA_DIR and set its mode to 0700. It must persist across container recreation. Do not place it in the image or a temporary container filesystem.

## Allowlisted configuration

The currently documented gate target is:

- Repository: JasonNguyen1205/feyes
- Repository ID: 1108277770
- PR: #11
- Base: refs/heads/main
- Head: refs/heads/feature/issue-2-opposite-roi-check
- Required checks: exact names from the gate policy and current workflow; confirm against the live PR before activation rather than assuming names.

Required non-secret variables: FEYES_GITHUB_GATE_REPOSITORY, FEYES_GITHUB_GATE_REPOSITORY_ID, FEYES_GITHUB_GATE_PULL_REQUEST, FEYES_GITHUB_GATE_BASE_REF, FEYES_GITHUB_GATE_HEAD_REF, FEYES_GITHUB_GATE_REQUIRED_CHECKS, FEYES_GITHUB_GATE_DATA_DIR.

Required credentials: FEYES_GITHUB_APP_ID, FEYES_GITHUB_APP_INSTALLATION_ID, FEYES_GITHUB_APP_PRIVATE_KEY_PEM_FILE. The webhook secret must be supplied via FEYES_GITHUB_WEBHOOK_SECRET_FILE.

## Preflight

Run from server/ in the deployment image or an environment with the server dependencies installed:

    PYTHONPATH=. python scripts/github_gate_preflight.py

The preflight is read-only. It validates the enabled flag, repository/PR scope, App IDs, PEM shape, webhook secret length, unique required checks, pre-existing private state directory, and regular non-symlink secret files with no group/other permissions. It does not contact GitHub, create directories, initialize SQLite, register the webhook, start a worker, or restart a service.

## Activation and rollback — future operator procedure

1. Confirm App installation and the exact minimum required permissions separately.
2. Provision secrets using the approved host secret-handling procedure.
3. Confirm the target PR/head/base and exact check names from GitHub.
4. Run the preflight and verify the output contains no secret material.
5. Review the Compose override diff and effective non-secret configuration.
6. Enable only the DEV override, then recreate only the DEV service in a planned window. Confirm Docker health, webhook registration, inbox persistence, and authoritative read-only reconciliation.
7. Roll back by disabling/removing the DEV override and recreating only the DEV service. Preserve the gate state directory for evidence; do not delete it during rollback.

No activation is authorized or performed by this change.
