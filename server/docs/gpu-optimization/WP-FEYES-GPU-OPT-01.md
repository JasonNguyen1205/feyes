# WP-FEYES-GPU-OPT-01 — RTX 5080 DEV runtime optimization

## Scope and safety

- Host: `FVN-ML-001` (`10.100.10.156`), workspace `/home/jason_nguyen/feyes`.
- DEV container only: `visual-aoi-server-dev`, host port `127.0.0.1:5200`.
- Physical GPU: RTX 5080 UUID `GPU-94964985-6856-b2de-f73e-07e6c2da86a2` (logical `cuda:0` in DEV).
- Production (`visual-aoi-server`, GPU 0) and E2E (`visual-aoi-server-e2e`, GPU 1) were not recreated or reconfigured.

## Finding

The DEV Compose environment forced `CUDA_FORCE_PTX_JIT=1`. This was a historical workaround for PyTorch 2.5.1+cu121, which lacked RTX 5080 `sm_120` support for cuDNN Conv2D kernels. The current DEV/E2E image uses PyTorch `2.7.1+cu128`. A Conv2D test passed in both DEV (with a one-command `CUDA_FORCE_PTX_JIT=0` override) and E2E (already configured with `0`). The forced PTX JIT is no longer needed for this image and adds unnecessary JIT compilation work.

## Change

Added `server/docker-compose.dev.gpu-optimization.yml`, a DEV-only Compose overlay setting `CUDA_FORCE_PTX_JIT=0`. Existing GPU UUID pin, image, ports, volumes, certificate mount, restart policy and service command remain inherited from the existing local DEV manifest.

Applied using:

```bash
docker compose \
  -f /home/jason_nguyen/feyes/server/docker-compose.dev.yml \
  -f /home/jason_nguyen/feyes/.worktrees/wp-feyes-gpu-opt-01/server/docker-compose.dev.gpu-optimization.yml \
  up -d --force-recreate visual-aoi-server-dev
```

Rollback: recreate DEV using only the original `docker-compose.dev.yml`; this restores `CUDA_FORCE_PTX_JIT=1`. No rollback was needed.

## Evidence

- Before change, DEV health returned `healthy`, `active_sessions=0`.
- DEV was recreated with the same image `visual-aoi-server:tls-candidate-20261221-2350`, same host port `5200`, same named volumes and read-only CA bundle mount, same GPU UUID and restart policy.
- After change, DEV health returned `healthy`, `active_sessions=0`.
- Runtime environment now contains `CUDA_FORCE_PTX_JIT=0`.
- DEV CUDA Conv2D passed: output `(1, 8, 128, 128)`, first-call latency `126.65 ms`, peak allocated `0.69 MiB`.
- DEV MobileNetV2 feature extractor passed: output `(1, 1280, 7, 7)`, first-forward latency `158.49 ms`, peak allocated `84.15 MiB`.
- E2E remains healthy and retains `CUDA_FORCE_PTX_JIT=0` and GPU 1 visibility.
- Ollama `bge-m3` remains loaded on GPU 1; no service restart or setting change.
- Production remains running and unchanged on GPU 0.

## Remaining optimization work

- Benchmark warmed-up p50/p95 throughput under concurrent Ollama embedding requests.
- Tune FEYES batch size and allocator fraction only after a verified model checkpoint is available.
- No training or full-dataset inference was started; PCB-Vision author-verified checkpoint remains unavailable.

## Warmed-up benchmark — 2026-12-24

Environment: DEV container, PyTorch 2.7.1+cu128, CUDA 12.8, RTX 5080 UUID `GPU-94964985-6856-b2de-f73e-07e6c2da86a2`. Synthetic MobileNetV2 feature extractor (`weights=None`, random initialization), RGB 224x224 input, 8 warm-up iterations and 35 measured iterations. Ollama `bge-m3` was resident on the same GPU. No FEYES dataset images or trained weights were used.

| Precision | Batch | p50 ms | p95 ms | Images/s | Peak allocated MiB |
|---|---:|---:|---:|---:|---:|
| FP32 | 1 | 1.100 | 1.129 | 909 | 19.5 |
| FP32 | 4 | 1.110 | 1.122 | 3,605 | 51.8 |
| FP32 | 8 | 1.404 | 1.411 | 5,700 | 95.2 |
| FP32 | 16 | 2.518 | 2.531 | 6,354 | 182.0 |
| FP16 AMP | 1 | 1.480 | 1.544 | 676 | 14.4 |
| FP16 AMP | 4 | 1.436 | 1.471 | 2,785 | 31.4 |
| FP16 AMP | 8 | 1.385 | 1.421 | 5,778 | 54.1 |
| FP16 AMP | 16 | 1.664 | 1.672 | 9,614 | 99.4 |

Interpretation: AMP is not beneficial for single-image latency in this synthetic MobileNet workload; batch 16 AMP gives about 51% higher throughput than batch 16 FP32 and uses less peak allocated memory. This is not a PCB U-Net or FEYES model benchmark and must not be used to select production batch size. Real U-Net 640x640 throughput, accuracy, and VRAM peak must be measured with an approved checkpoint.

Ollama concurrent-load probe: 16 `bge-m3` embedding requests, 8 client workers, all returned 1024 dimensions; p50 86.83 ms, p95 163.68 ms, max 168.67 ms, total 0.203 s. This is a small local synthetic probe, not a sustained-load SLA.

## Reproducible tools

- `server/scripts/benchmark_gpu_runtime.py`: UUID-guarded synthetic MobileNetV2 batch/AMP benchmark.
- `server/scripts/benchmark_ollama_embeddings.py`: bounded concurrent embedding latency probe using Python standard library.

## Tuning recommendation

- Keep Ollama `OLLAMA_NUM_PARALLEL=1` and `OLLAMA_MAX_QUEUE=20` as-is for now; the 8-worker probe completed without errors.
- FEYES real-model pilot should begin at batch 1 FP32 for lowest complexity and latency; compare batch 4/8 FP32 and AMP only after a verified checkpoint exists.
- Keep per-process allocator cap at 0.50 until actual U-Net peak memory is measured. Do not raise concurrency or start training concurrently with Ollama without a shared GPU scheduler.
