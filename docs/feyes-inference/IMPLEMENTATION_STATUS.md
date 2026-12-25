# WP-FEYES-COMPONENT-DETECT-01 — Implementation evidence

- GitHub issue: https://github.com/JasonNguyen1205/feyes/issues/4
- Branch: `feature/wp-feyes-component-detect-01`
- Base commit: `b9ce1c384ac92bbce24d30f81a46686fcf717ac3` (`origin/main`)
- Host: `FVN-ML-001`
- Worktree: `/home/jason_nguyen/feyes/.worktrees/wp-feyes-component-detect-01`
- Scope: isolated worker foundation and DEV-only metadata schema. Existing dirty main worktree was preserved and not edited.

## Implemented

- Standalone CLI, deterministic RGB preprocessing contract and JSONL manifest ingestion.
- SHA-256 validation and deduplication by unique content, retaining logical source IDs.
- Pinned PCB-Vision U-Net architecture adapter with strict state-dict loading and fail-closed behavior when checkpoint is absent.
- Semantic mask connected-component proposals with explicit `is_ground_truth=false` and `review_status=unreviewed`.
- Atomic artifact/manifest writes, per-image failure recording, local manifest resume by run ID, and COCO package metadata exporter.
- DEV PostgreSQL migration for model artifact, run, item and artifact metadata; seeded PCB-Vision model as `blocked_checkpoint`.
- FEYES instance taxonomy starter and grouped-split/review requirements.

## Verification

- `PYTHONPATH=server python3 -m pytest -q server/tests/feyes_inference --disable-warnings`: **11 passed, 1 warning** (re-run 2026-12-24).
- PostgreSQL-backed CLI dry-run against one verified v1 image succeeded; repeat invocation reused the same run UUID and kept one item (idempotency verified).
- PostgreSQL metadata remains isolated to `feyes_vision_dev`; dry-run recorded one `planned` run and one `pending` item.
- `python3 -m compileall -q server/feyes_inference`: passed.
- PostgreSQL migration applied and reapplied successfully (idempotency check) against `feyes_vision_dev` only.
- DEV metadata counts after migration: 1 model artifact, 0 runs, 0 items, 0 output artifacts.
- Model registry status: `blocked_checkpoint`; checkpoint SHA is null.
- `git diff --check`: passed.
- GPU jobs launched: none. Production/AOI, MES, Data Miner, camera services and existing sessions changed: none.

## Remaining blockers / not represented as completed

1. Official author-verified `RGB_unet.pth` checkpoint and provenance are unavailable in the pinned source snapshot. Real model inference and upstream smoke metrics remain blocked.
2. Exact upstream training normalization statistics have not been established; 640x640 is only the candidate baseline, and defaults are explicit identity normalization.
3. PostgreSQL lifecycle is now wired for the CLI, but real inference and artifact rows remain untested because no verified checkpoint is available. Filesystem manifest is still the detailed run evidence file; PostgreSQL is the resumable execution index.
4. GPU ownership/isolation is now verified at the host level: Ollama `CUDA_VISIBLE_DEVICES` is pinned to GPU 1 UUID `GPU-94964985-6856-b2de-f73e-07e6c2da86a2`; DEV/E2E remain on GPU 1 and Production remains on GPU 0. Ollama embedding endpoint and 16-request concurrent probe passed. No FEYES model inference was launched.
5. FEYES pilot, human-review metrics, full-batch reconciliation, and training/evaluation of FEYES instance segmentation are pending these gates.

## Safety invariants

No source images are modified. No existing annotations, labels, splits, dataset seal state, Production service, MES, Data Miner, camera or GPU workload is modified. Connected-component outputs are proposals only and cannot be promoted to ground truth by this worker.

## Follow-up implementation milestone

- PostgreSQL repository adapter now handles run identity, item registration/status, artifact metadata and completion checks.
- Completion/resume requires the DB item status plus both output artifacts to exist and match their stored SHA-256 values; otherwise the item is eligible for reprocessing.
- Checkpoint registration now requires an expected SHA-256, traceable source URL and explicit operator attestation identity. The actual checkpoint bytes are hashed and must match before model status can become `ready`.
- Migration adds checkpoint source/verification fields idempotently.
- DEV database-backed dry-run was executed twice with the same dataset/model/config: same run UUID reused, exactly one run and one pending item retained.
- Dataset-version resolver was run read-only over v1: resolved 2,462 unique objects and 2,817 logical image references; all object paths existed and SHA-256 checks passed (2,461 verified, 1 quarantined).
- Verified source image remained read-only. Annotation item count remained 0; dataset version remained draft; no split or annotation mutation.
- No GPU inference was started. Checkpoint absent remains the real-inference blocker.


## Follow-up verification — 2026-12-24

- Rechecked upstream PCB-Vision remote refs: main and two patch branches; only tag `Classification`. GitHub Releases API returned one release (`Hyperspectral Imaging Classification`) with no binary assets. No `.pth`, `.pt`, `.ckpt`, `.onnx`, `.safetensors`, `.h5` or `.weights` file exists in the pinned source tree. Therefore no author-verified RGB U-Net checkpoint can be sourced from the upstream repository/release at this time.
- Re-ran the complete inference package test suite with the documented `PYTHONPATH=server` import root: **11 passed, 1 warning**. Initial invocation without `PYTHONPATH` failed collection because this source-tree package is not installed; this is an invocation/environment issue, not a test failure.
- `PYTHONPATH=server python3 -m feyes_inference --help`: passed; CLI exposes dry-run, manifest/DB, checkpoint attestation, strict GPU UUID and AMP options.
- No changes to dataset images, annotation records, dataset splits, PostgreSQL state, Production, MES, Data Miner or camera services.
