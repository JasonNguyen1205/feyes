# WP-FEYES-TRAINING-DATA-01 — implementation status

Status: PARTIAL — grouped split, training gate, review packet export, authorization policy, and isolated DEV review API with authenticated browser review UI plus read-only adjudication queue implemented and unit-tested. Reviewer credential provisioning, reviewer workflow execution, adjudication, and LAN/TLS deployment remain pending.

## Authorization policy

- Anonymous access is explicitly allowed for `operation.read` and `operation.execute`.
- Anonymous access is denied for review read/submit, adjudication, assignment management, product configuration mutation, and golden-reference mutation.
- Reviewer access is restricted to the authenticated subject's own assignment.
- Adjudication is restricted to adjudicator/admin; assignment and configuration/golden mutations are admin-only.
- The policy module and standalone Flask review API are isolated from the existing Production Flask API. No Production route or middleware has been modified.
- Added salted-scrypt account provisioning, opaque expiring bearer sessions, logout/revocation, own-assignment listing, immutable review submissions, and fail-closed taxonomy enforcement.
- Added a self-contained browser review UI, authenticated assignment detail/image routes, SHA-256 verification before image delivery, root-constrained object paths, and exact candidate-reference mapping validation.
- Added adjudicator/admin-only read-only queue and detail endpoints; independent reviewer counts and label disagreement are surfaced without auto-resolution or adjudication writes.
- Assignment DB is opened read-only; auth and review submissions use a separate DEV DB.

## Verification

- `PYTHONPATH=server python3 -m pytest -q server/tests/feyes_training --disable-warnings` — 29 passed.
- `python3 -m compileall -q server/feyes_training` — passed.
- `git diff --check` — passed.
- No source dataset / annotation DB writes, no Production changes, no GPU training, no commit or push.

## Remaining

1. Provision distinct reviewer identities for Peter and Alvin using private credential handoff.
2. Complete the 400 assigned reviews; submissions remain separate from source annotations.
3. Owner approval of adjudication policy (agreement handling, disagreement resolution, uncertain labels, missing reviewers, reference verification); only then implement adjudication writes.
4. Deploy the DEV service behind TLS/reverse proxy and verify network access controls before LAN access.

## Owner-approved taxonomy and DEV runtime

- Approved taxonomy persisted in `server/config/feyes_review_taxonomy.json`:
  - appearance: `pass`, `fail`, `uncertain`
  - golden_difference: `same`, `different`, `uncertain`
- DEV service started on `FVN-ML-001` at `127.0.0.1:8765` (loopback only), process PID 4105497.
- Health endpoint returned `ok` and both configured task names.
- Anonymous `GET /review/tasks` returned HTTP 401 as expected.
- Separate auth DB: `/mnt/data_storage/feyes-audit/feyes-review-dev/auth.sqlite3`.
  It currently contains zero users, sessions, and submissions. No credentials were generated.
- Assignment DB remains read-only; source SHA-256 remains unchanged.
- This is a Flask DEV server, not a production-grade WSGI deployment and not exposed to the network.


## Browser review UI and image integrity

- UI route: `/review/ui`; it uses no external JS/CDN dependencies and keeps the bearer token in page memory only.
- Reviewers see only their own assignments and can open original image + mapped golden-difference candidate reference.
- Metadata shown: product, session, ROI, image role, dimensions, image ID and SHA-256.
- Image delivery is assignment-scoped, constrained to the configured dataset root, and fails closed if object SHA-256 differs from the manifest.
- Golden-difference submission validates the exact candidate-reference mapping server-side; the checkbox is a reviewer attestation, not an automated ground-truth decision.
- `FEYES_REVIEW_DATASET_ROOT` is required for image review and candidate mapping. Runtime remains loopback-only pending TLS/reverse-proxy deployment.


## Adjudication queue (read-only)

- `GET /adjudication/queue`: adjudicator/admin only; aggregates immutable reviews by sample/task and reports independent reviewer count, distinct labels, agreement/disagreement indicator and readiness.
- `GET /adjudication/queue/<task>/<sample_id>`: returns reviewer submissions and notes for audit.
- Both endpoints are read-only. There is no adjudication write endpoint and no automatic consensus-to-ground-truth promotion.
- Reviewer identities are counted distinctly; a single review remains `awaiting_independent_review`.
