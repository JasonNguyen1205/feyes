# FEYES training data preparation — WP-FEYES-TRAINING-DATA-01

## Purpose

Prepare reproducible, leakage-safe train/validation/test candidates from the FEYES vision dataset. This package does not create labels, promote annotations, alter source images, or start model training.

## Dataset evidence (2026-12-24)

- Source dataset: `/mnt/data_storage/feyes-vision-datasets/WP-FEYES-VISION-DATA-01-v1`.
- Logical records: 2,817; unique SHA-256 objects: 2,462; duplicate logical references: 355.
- Manifest SHA-256: `8bb210b8abde534b2b91d93dc590f02acb1e330c79897f281d16716bdfc4d448`.
- Source kinds: 1,537 product records and 1,280 session records.
- All 2,817 rows are `unlabeled`; no appearance or golden-difference label is populated.
- SQLite annotation store: 0 annotation rows, 0 independent reviews, 0 adjudications, 400 review assignments.
- One record has zero image dimensions in the source manifest and remains subject to the existing quarantine policy.

## Grouping and leakage prevention

Each logical image is unioned with every other record sharing any of:

1. `product_id`;
2. effective session ID;
3. content SHA-256.

The effective session ID normally uses `session_id`. For session records whose `session_id` is the storage placeholder `_client_writable`, the actual UUID is recovered from the first path segment below that namespace in `source_relative_path`. This avoids incorrectly treating `_client_writable` as one physical inspection session.

Connected components are indivisible groups. This also joins product/session groups when the same content hash appears in both. Group IDs are SHA-256-derived from sorted record identities; assignment order uses a seed-derived stable tie-breaker, so assignment is independent of CSV row ordering.

## Candidate split

Seed `20261224`, requested ratios 70/15/15:

| Split | Logical images | Actual ratio | Groups |
|---|---:|---:|---:|
| Train | 1,874 | 66.52% | 174 |
| Validation | 541 | 19.20% | 1 |
| Test | 402 | 14.27% | 29 |

There are 204 connected groups. Largest groups contain 633, 541 and 259 logical records. Consequently the exact 70/15/15 target cannot be met without splitting a leakage group. The candidate deliberately keeps those groups intact. In particular, validation currently consists of one connected group and is not statistically representative; this split must be reconsidered after labels and additional independent groups become available.

Leakage audit results: zero cross-split overlaps for product ID, effective session ID and SHA-256.

## Output location

Outputs are written outside the dataset root:

`/mnt/data_storage/feyes-audit/WP-FEYES-TRAINING-DATA-01-20261224/split-candidate-v1/`

- `split_manifest.csv`: source provenance plus `effective_session_id`, `group_id`, candidate `split`, and `split_status=candidate_unlabeled`.
- `split_summary.json`: source manifest hash, output hash, group/split counts, ratios and leakage audit.

The original dataset manifest and annotation SQLite DB are read-only inputs. The original `split` field is retained as `source_split_status`; it is not overwritten in the source dataset.

## Reproduce

```bash
PYTHONPATH=server python3 -m feyes_training \
  --images-csv /mnt/data_storage/feyes-vision-datasets/WP-FEYES-VISION-DATA-01-v1/manifests/images.csv \
  --annotations-db /mnt/data_storage/feyes-vision-datasets/WP-FEYES-VISION-DATA-01-v1/annotations.sqlite3 \
  --output-dir /mnt/data_storage/feyes-audit/WP-FEYES-TRAINING-DATA-01-20261224/split-candidate-v1 \
  --seed 20261224
```

## Training gate

`feyes_training.training_gate.validate_training_gate` is fail-closed per task (`appearance_ok_ng` or `golden_roi_difference`). A train record must have `label_status=adjudicated` and the task-specific label, and the review DB must contain task adjudications. Current data fails both conditions. Do not launch GPU training, treat candidate splits as final, or use connected-component proposals as ground truth.

## Next required work

1. Complete independent reviews and adjudications using the approved reviewer workflow.
2. Confirm task label vocabularies and adjudication policy; do not infer labels from file roles or image differences.
3. Build task-specific reviewed exports with immutable image SHA-256 provenance.
4. Recompute group split candidates; assess group-level class balance and the single-group validation limitation.
5. Only then implement/run supervised training and evaluation, initially CPU/synthetic smoke tests and subsequently a controlled GPU 1 pilot.

## Human review packet export

The existing calibration assignments are 100 samples per task, double-assigned to Peter and Alvin (400 assignment rows total). `feyes_training.review_packets.export_review_packets` exports four reviewer/task CSVs with immutable image object paths and SHA-256 values. Golden-difference packets include the candidate reference path and explicitly retain `candidate_only_requires_human_verification`; this mapping is not promoted to ground truth. Review label and notes fields are blank. Export reads SQLite in read-only mode and does not write annotations.

Current packet output:

`/mnt/data_storage/feyes-audit/WP-FEYES-TRAINING-DATA-01-20261224/review-packets-v1/`

The reviewer IDs in the source assignments are labels only; the audit found no authenticated reviewer accounts or review application in the FEYES source tree. Packets are prepared for human handoff, not submitted on behalf of Peter or Alvin. Task IDs are `appearance` and `golden_difference`; the training gate now uses these same canonical IDs and maps them to the corresponding manifest label fields.


## DEV human-review application

The standalone review service exposes a local browser UI at `http://127.0.0.1:8765/review/ui`.
Set `FEYES_REVIEW_DATASET_ROOT` to the immutable dataset root when launching the service; the runner uses this value only to resolve image object paths and the candidate-reference CSV. The source assignment/annotation DB remains opened with SQLite `mode=ro`; review submissions are written only to the separate DEV auth DB.

The UI requires an authenticated reviewer account, lists only that account's assignments, and displays the assigned original image, product/session/ROI metadata, image dimensions and SHA-256. Golden-difference tasks may display a mapped candidate reference, clearly marked as unverified candidate-only data. Image endpoints enforce assignment ownership, constrain resolved paths to the dataset root, and verify the full object SHA-256 before delivery. A golden-difference submission must reference the exact candidate mapped to that assignment and include the reviewer's explicit visual-verification attestation. Submissions are immutable per reviewer/sample/task.

The UI and API remain loopback-only. Do not expose this Flask development server directly to a LAN; a separate TLS reverse-proxy deployment and access-control review is still required.


## Adjudication queue

Adjudicator/admin roles can inspect `GET /adjudication/queue` and the per-sample detail endpoint. The queue surfaces whether at least two distinct reviewers have submitted and whether their labels differ. It is deliberately read-only: agreement is not automatically promoted to ground truth, disagreement is not auto-resolved, and no adjudication record can be written until the Owner approves the adjudication protocol.
