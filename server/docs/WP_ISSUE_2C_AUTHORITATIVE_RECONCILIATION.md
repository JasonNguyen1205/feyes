# WP-ISSUE-2C — Authoritative PR reconciliation

## Scope and security boundary

This package evaluates the configured PR using an injected **read-only** `GitHubReadClient`. Webhook deliveries are only wake-up signals; no webhook payload field is used to decide the gate. The caller must supply a client authenticated with an installation token that has repository metadata, Pull requests: read, and Checks: read. Token minting, network transport, App installation, and credential provisioning remain outside this work package.

## API contract

`GitHubReadClient` exposes:

- `get_pull_request(repository, number) -> PullRequestSnapshot`: authoritative repository ID, PR number/state/merged flag, base/head refs, and base/head commit SHAs.
- `list_check_runs(repository, head_sha) -> Sequence[CheckRunSnapshot]`: Check Runs queried for the exact current head SHA. Each record includes name, head SHA, status, conclusion, and App ID.

`AuthoritativeReconciler.reconcile() -> GateState` fetches PR state, validates identity and refs, fetches checks pinned to the observed head SHA, then fetches the PR again. A changed head/base SHA, state, or ref yields `STALE`. A closed/merged PR, identity mismatch, or ref mismatch yields `FAIL`. GitHub API errors propagate to the inbox worker for bounded retry; they are never converted to PASS.

## State semantics

- `PENDING`: required trusted check missing or still running.
- `PASS`: every configured required check has completed successfully for the exact observed head SHA and trusted App ID.
- `FAIL`: invalid PR identity/lifecycle/ref or any required trusted check has a terminal non-success conclusion. `neutral` and `skipped` are not success.
- `STALE`: PR identity tuple changed while checks were being read; the next trigger must reconcile the current generation.

State is scoped by immutable repository ID + PR number. SQLite compare-and-set increments a version and rejects a worker whose expected version is no longer current. This prevents a late worker from overwriting a newer committed result. Duplicate/out-of-order events cause fresh reads; they do not replay event snapshots.

## Required checks and trust

The policy explicitly lists required check names and one trusted GitHub App ID. A same-name check from another App, or a Check Run for another SHA, is ignored and cannot satisfy a requirement. Conflicting completed runs for a required name fail closed; no timestamp/order heuristic is assumed by this initial contract.

## Operational limitations

This is an evaluation engine, not merge enforcement. It does not publish Check Runs, install an App, set branch rules, prevent direct merges, or provide an actual GitHub HTTP implementation. A deployment adapter must implement `GitHubReadClient`, use short-lived installation credentials, handle pagination, and query the check-runs endpoint with the exact SHA. Hard blocking requires a separately authorized GitHub ruleset / required-check configuration and an appropriate trust boundary.

## Validation

Tests use a deterministic fake GitHub client and local SQLite. They cover exact-SHA and trusted-App aggregation, missing/in-progress/neutral/skipped/failure checks, PR identity/lifecycle/ref mismatch, head/base changes during evaluation, API errors, duplicate/out-of-order triggers, and CAS fencing.
