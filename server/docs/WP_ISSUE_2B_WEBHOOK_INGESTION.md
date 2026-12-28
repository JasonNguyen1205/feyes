# WP-ISSUE-2B — Durable GitHub App Webhook Ingestion

Tracking issue: [#13](https://github.com/JasonNguyen1205/feyes/issues/13).

## Scope and isolation

This package adds an opt-in Flask blueprint and a dedicated SQLite inbox for the FEYES PR-specific gate. It does not modify `server/server/simple_api_server.py`, inspection routes, MES integrations, cameras, Production datasets, GitHub rulesets, or branch protection.

Allowlisted identity inherited from WP-ISSUE-2A:

- Repository: `JasonNguyen1205/feyes` (repository ID `1108277770`)
- PR: `#11`
- Base: `refs/heads/main`
- Head: `refs/heads/feature/issue-2-opposite-roi-check`

The endpoint is not registered on the existing AOI API. A future deployment composition must explicitly register the returned blueprint on a separate integration-only Flask app or isolated service.

## Components

- `endpoint.py`: verifies and scopes webhook requests, then durably enqueues them.
- `inbox.py`: SQLite WAL inbox, unique delivery IDs, atomic claim leases, retries, dead-letter inspection and stale-worker fencing.
- `webhook.py`: HMAC verification and repository/PR/ref/SHA allowlist checks (WP-ISSUE-2A).
- `DeliveryWorker`: invokes an injected reconciler; no GitHub API client is embedded.

## HTTP contract

`POST /integrations/github/webhook`

| Condition | HTTP | Behavior |
|---|---:|---|
| Valid signature, supported event, in-scope PR, durable insert | 202 | `accepted=true`, `duplicate=false` |
| Same delivery ID and same body digest | 202 | Idempotent duplicate; no second queue row |
| Same delivery ID but different body digest | 409 | Conflict logged; original row retained |
| Invalid/missing signature | 401 | No JSON parsing or persistence |
| Invalid JSON or unsupported event/header | 400 | No persistence |
| Valid event outside repository/PR/ref allowlist | 202 | Ignored; no persistence |
| Payload exceeds configured maximum (default 1 MiB) | 413 | Rejected before JSON parsing |
| Durable store unavailable | 503 | Caller can retry; no success acknowledgement |

The endpoint acknowledges only after the SQLite transaction commits. It must not acknowledge a webhook that was not durably stored.

## Persistence and concurrency

The inbox schema stores delivery ID (primary key), event name, normalized JSON payload, SHA-256 digest of the exact signed raw body, status, attempt count, receive/update timestamps, next retry time, lease token/expiry, error and result metadata.

SQLite uses WAL and `BEGIN IMMEDIATE` for enqueue and claim. Unique delivery IDs serialize duplicate deliveries, including concurrent requests. A delivery ID reused with a different digest is treated as a conflict, not as a valid duplicate.

The database path must be explicitly configured inside the FEYES workspace in a dedicated gate-owned runtime directory (for example, `.runtime/github-gate/webhooks.sqlite3`). The directory must be provisioned explicitly with restrictive permissions; this package does not create parent directories. The database file is set to mode `0600` on initialization. Configure backup and disk monitoring. No default production path is selected by this package. The SQLite database is gate-owned state only.

## Worker lifecycle

`queued -> processing -> processed`

`processing -> retry -> processing -> ... -> dead`

- A worker claims one eligible row under an atomic write transaction and receives a random lease token.
- A crashed worker's expired lease can be reclaimed.
- A worker whose lease was superseded cannot commit a late result (`lease_token` compare-and-set).
- Transient exceptions use bounded exponential backoff (default base 2 seconds, capped at 15 minutes, maximum 8 attempts).
- `PermanentDeliveryError` moves the delivery to the dead-letter state immediately.
- A crashed final attempt is dead-lettered after its lease expires, avoiding permanently stuck rows.
- `list_dead_letters()` exposes bounded operational metadata; payloads are not included in this listing.

The worker is invoked by an external supervised process/scheduler. This change intentionally does not start a background thread inside the AOI server or install a process manager.

## Out-of-order and stale events

Webhook bodies are notification snapshots, not authoritative state. The reconciler must fetch the current PR by repository + PR number and verify:

1. PR remains open and targets `main`.
2. Current head ref and SHA match the allowlisted branch and the SHA being evaluated.
3. Current base SHA is the expected base snapshot for the decision; if changed, mark the decision stale and rerun required checks.
4. Check runs/statuses are read for the exact current head SHA.

Do not use webhook arrival time or action ordering as a substitute for current GitHub state. Check Run/Check Suite deliveries with no PR association are queued only as repository-scoped candidates after repository identity and head-SHA validation. The worker MUST fetch PR #11 and compare the current PR head SHA to the candidate check SHA before considering the check. A non-matching SHA is stale/out-of-scope and must not advance gate state. The worker interface deliberately injects this reconciler; it does not infer PASS/FAIL from payload fields.

## Operational controls

- Keep the integration service separate from the AOI API and expose only the webhook route.
- Configure TLS at the ingress, request body limit, rate limits, secret rotation and redacted logs.
- Return 503 on durable storage failure so GitHub can redeliver.
- Supervise the worker independently; alert on queue age, retry count, dead letters, expired leases, DB growth and processing latency.
- Restrict DB file access to the integration service account; encrypt/backup according to deployment policy.
- Never log webhook secrets, App private keys, installation tokens, or full payloads by default.

## Deferred

- Actual GitHub App registration/installation and credentials.
- Installation token minting and authenticated GitHub REST client.
- Authoritative PR/check reconciler implementation.
- Gate state machine and Check Run publication.
- Any merge enforcement, branch ruleset or merge broker.

## Tests

Run from `server/`:

    python -m pytest tests/test_github_gate_foundation.py tests/test_github_gate_inbox.py -q

Coverage includes durable reopen, duplicate and conflicting IDs, concurrent duplicate enqueue, exclusive worker claims, expired leases, stale worker fencing, bounded retries, dead letters, authenticated Flask endpoint behavior, payload limits, PR isolation, unassociated check candidate handling, and out-of-order old head/base event reconciliation.
