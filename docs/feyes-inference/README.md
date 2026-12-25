# FEYES Offline Component Inference

This is an offline CLI worker. It does not run inside the Production Flask/AOI process and does not write annotations or ground truth.

## Current state / hard gate

The PCB-Vision repository is pinned to `f2926dd87d8c2c3e9724335e00716c1a47e6fafa`. Its RGB U-Net expects 3 input channels and 4 output classes (`0 others`, `1 IC`, `2 capacitor`, `3 connector`). The repository snapshot contains no trained checkpoint. Real inference therefore fails closed until an author-verified `RGB_unet.pth` is obtained and its SHA-256 recorded. Never substitute random weights.

The baseline preprocessing is explicit 640x640 RGB, float32 [0,1], mean/std parameters supplied by the operator. Defaults are identity normalization; they are not asserted to reproduce the paper's training preprocessing. Use training-split-derived, versioned statistics before evaluating a checkpoint.

## Manifest

JSONL, one row per logical source record: `{"path":"/absolute/path/image.jpg","image_id":"optional-source-id","sha256":"optional-expected-sha256"}`. Repeated byte-identical images are deduplicated by SHA-256 into one inference item while retaining their logical image IDs.

## Dry run

Explicit JSONL manifest:

```bash
PYTHONPATH=server python -m feyes_inference \
  --manifest /path/to/manifest.jsonl --output /mnt/data_storage/feyes-inference \
  --dry-run
```

Resolve a registered dataset version from PostgreSQL DEV (read-only source tables; the dry-run records planned run/item metadata):

```bash
PYTHONPATH=server python -m feyes_inference \
  --db-dsn "$FEYES_DEV_DSN" \
  --dataset-version-id 00000000-0000-4000-8000-000000000102 \
  --object-root /mnt/data_storage/feyes-vision-datasets/WP-FEYES-VISION-DATA-01-v1 \
  --output /mnt/data_storage/feyes-inference --dry-run
```

## Real inference (blocked until checkpoint + runtime + GPU gates pass)

```bash
PYTHONPATH=server python -m feyes_inference \
  --manifest /path/to/manifest.jsonl --output /mnt/data_storage/feyes-inference \
  --checkpoint /approved/path/RGB_unet.pth --device cpu
```

CUDA execution is opt-in and guarded by the physical GPU UUID. Example for the DEV container, where GPU 1 is exposed as logical `cuda:0`:

```bash
python -m feyes_inference --manifest /path/to/pilot.jsonl --output /path/to/output \
  --checkpoint /approved/path/RGB_unet.pth --checkpoint-sha256 <sha256> \
  --checkpoint-source-url <official-release-url> --checkpoint-verified-by <reviewer> \
  --device cuda:0 --device-uuid GPU-94964985-6856-b2de-f73e-07e6c2da86a2 \
  --gpu-memory-fraction 0.50 --amp
```

The worker rejects CUDA if the expected UUID is absent or mismatched. `--gpu-memory-fraction` caps the PyTorch caching allocator per process (default 0.50; accepted 0.05-0.90); it is not a reservation and does not constrain Ollama or other processes. `--amp` enables FP16 autocast. TF32 is enabled for eligible FP32 operations. Use one inference process at a time while Ollama shares GPU 1; do not start batch/training concurrently. GPU 0 remains Production-owned. No real inference is possible until a verified checkpoint is supplied.

## PostgreSQL-backed run lifecycle

Install `psycopg[binary]` from `server/requirements.txt`. Supply `--db-dsn` and the existing `--dataset-version-id` to persist run/item/artifact state in the isolated DEV schema. The DSN should be passed through a protected environment variable or secret file, never a command-line literal in shell history. `--run-type` distinguishes baseline/batch/evaluation; dry runs are stored as `dry_run`. The unique dataset-version/model/run-type/config hash returns the same run ID on repeat invocation. Items are keyed by run + image SHA. A completed item is skipped only when the database says succeeded and both mask/proposal artifact files still match their stored checksums.

Before a real inference run, require all three explicit checkpoint attestations: `--checkpoint-sha256`, `--checkpoint-source-url`, and `--checkpoint-verified-by`. The worker computes the actual file hash, requires an exact match, strict-loads the model, then records the checkpoint URI/hash/source/verification identity in `model_artifact`. These flags represent an operator's source verification; they do not independently prove the URL is authoritative. No checkpoint currently exists in the pinned source snapshot.

## Outputs and invariants

- `run_manifest.json`: immutable run configuration identity, per-SHA status and errors; rewritten atomically after each item for resumable evidence (reruns currently create a new run ID; DB-backed resume is a follow-up gate).
- `masks/<sha>.png`: lossless class-index mask resized back to original image dimensions.
- `proposals/<sha>.json`: connected components with bbox `[x_min,y_min,x_max,y_max]`, area and explicit `is_ground_truth=false`.
- COCO exporter labels the package as model-generated proposals, not ground truth.
- Original image files are read only. Output artifacts are content hashed.

## PostgreSQL DEV migration

Apply `server/migrations/feyes_inference/001_inference_metadata.sql` only to `feyes_vision_dev`. It creates model/run/item/artifact metadata tables and never modifies existing annotation records. A production database is out of scope.

## FEYES target-domain instance taxonomy (foundation)

Keep PCB-Vision's semantic classes namespaced and separate from the future FEYES instance taxonomy. Recommended hierarchy: `component_family` (IC, passive, connector, discrete, electromechanical, unknown) → `component_type` (resistor, capacitor, diode, transistor, inductor, connector, IC, other) → optional package/footprint. Instance labels should preserve instance ID, bbox/polygon/mask, board side, orientation, occlusion/truncation, reviewer state and provenance. Split train/validation/test by board/product/session/lot group, never adjacent frames or random image rows.

## Acceptance gates not yet satisfied

1. Obtain official checkpoint + provenance + SHA-256; operator-attest the source; strict load and upstream validation metrics.
2. Verify exact preprocessing and calculate channel stats from training split only.
3. Human-review a stratified 30–50 image FEYES pilot.
4. Resolve GPU 0/1 ownership and container UUID collision before any GPU execution.
5. Only then freeze a reconciled dataset manifest and consider full batch.

No model training, GPU inference, production integration, label promotion or dataset sealing is performed by this package.
