# FEYES authorization policy — DEV review workflow

## Policy decision

Routine **operation tasks are allowed for anonymous clients**. The policy
exposes only `operation.read` and `operation.execute` to the anonymous role.
This includes routine inspection-operation interactions; it does not grant
anonymous access to reviewer data, adjudication, assignment administration,
product configuration changes, or golden-reference mutations.

| Capability | Anonymous | Operator | Reviewer | Adjudicator | Admin |
|---|---:|---:|---:|---:|---:|
| `operation.read` | Allow | Allow | Allow | Allow | Allow |
| `operation.execute` | Allow | Allow | Allow | Allow | Allow |
| `review.read` (own assignment) | Deny | Deny | Allow | Allow | Allow |
| `review.submit` (own assignment) | Deny | Deny | Allow | Allow | Allow |
| `review.adjudicate` | Deny | Deny | Deny | Allow | Allow |
| `review.assign` | Deny | Deny | Deny | Deny | Allow |
| `config.mutate` | Deny | Deny | Deny | Deny | Allow |
| `golden.mutate` | Deny | Deny | Deny | Deny | Allow |

Review access is bound to the authenticated principal subject and the
assignment's reviewer ID. The server must derive identity from its verified
session/token; it must never trust a client-supplied reviewer ID. Reviewer
submissions are immutable; corrections should be represented as explicit
revision events rather than overwriting the original review.

## Implementation boundary

`server/feyes_training/permissions.py` is a pure policy module and is tested
without changing the existing Flask Production API. It does not implement
login/session issuance or connect to the source annotation database. Before
wiring this into the DEV review service, provision individual reviewer
credentials and an authentication backend. Do not use shared credentials or
allow anonymous review submission.

## Verification

Run:

```bash
PYTHONPATH=server python3 -m pytest -q server/tests/feyes_training
```

## DEV review service

The isolated Flask app is `feyes_training.review_service:create_app`; it is not
registered with or imported by `server/server/simple_api_server.py`.

- `GET /health`: anonymous liveness check.
- `POST /auth/login`: username/password; returns an opaque random bearer token.
- `POST /auth/logout`: revokes the presented token.
- `GET /auth/me`: authenticated principal identity.
- `GET /review/tasks`: lists only the authenticated reviewer's assignments.
- `POST /review/submissions`: accepts a review only for an assignment owned by
the authenticated principal; server supplies reviewer identity. One submission
per sample/task/reviewer is immutable.

Passwords are stored as salted scrypt hashes. Session tokens are stored only
as SHA-256 hashes and expire after eight hours by default. Authentication and
submission data live in a separate DEV auth DB. The assignment DB is opened
with SQLite `mode=ro`; it is never migrated or written by this service.

### Run locally

```bash
export FEYES_REVIEW_AUTH_DB=/mnt/data_storage/feyes-audit/feyes-review-dev/auth.sqlite3
export FEYES_REVIEW_ASSIGNMENTS_DB=/mnt/data_storage/feyes-vision-datasets/WP-FEYES-VISION-DATA-01-v1/annotations.sqlite3
export FEYES_REVIEW_BIND=127.0.0.1
export FEYES_REVIEW_PORT=8765
PYTHONPATH=server python3 -m feyes_training.run_review_service
```

Provision each account separately using `python3 -m feyes_training.provision_reviewer`
with `--auth-db` and `--username`; password entry uses hidden interactive input.
Never share reviewer credentials or put passwords/tokens in shell history,
source control, logs, or tickets. Use TLS before exposing beyond loopback.

`FEYES_REVIEW_TAXONOMY_JSON` is intentionally empty by default. Review writes
return HTTP 409 until the owner approves the exact label vocabulary for each
task. The service does not invent labels or auto-submit reviews. Golden
difference submission additionally requires an explicitly verified reference.

This is a DEV service skeleton and testable API, not yet deployed or exposed on
the network. No reviewer accounts have been provisioned.

## Approved task taxonomy (owner-approved 2026-12-24)

- `appearance`: `pass`, `fail`, `uncertain`.
- `golden_difference`: `same`, `different`, `uncertain`.

The service runner loads this vocabulary from
`server/config/feyes_review_taxonomy.json` by default. Environment override is
supported for controlled DEV testing. Golden-difference submissions must
include a reference image ID and explicitly set `reference_verified=true`;
this is a reviewer attestation, not an automatic verification of visual truth.


## Read-only adjudication queue

The DEV review API provides `GET /adjudication/queue` and
`GET /adjudication/queue/<task>/<sample_id>` for adjudicator/admin roles only.
The queue groups immutable submissions by sample/task, reports the number of
independent reviewer identities, flags pairs ready for adjudication, and shows
whether labels disagree. Detail exposes the original reviewer decisions and
notes for audit. These endpoints are read-only: no adjudication result can be
written yet. The queue does not auto-resolve agreement, disagreement, uncertain
labels, missing reviews, or reference-verification issues.

An owner-approved adjudication protocol is still required before adding any
write endpoint or promoting reviewed data into training labels.
