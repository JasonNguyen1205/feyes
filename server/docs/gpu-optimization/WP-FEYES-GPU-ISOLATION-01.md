# WP-FEYES-GPU-ISOLATION-01 — Ollama GPU visibility isolation

## Scope
- Host: FVN-ML-001, local Ollama service only.
- Ollama is restricted to physical GPU 1 UUID `GPU-94964985-6856-b2de-f73e-07e6c2da86a2`.
- GPU 0 remains reserved for Production.
- Existing model path, model, endpoint, proxy, queue, parallelism, Flash Attention and keep-alive settings are preserved.

## Before
- systemd drop-in `/etc/systemd/system/ollama.service.d/override.conf` exposed `CUDA_VISIBLE_DEVICES=0,1`.
- `bge-m3:latest` was resident on GPU 1 (~948 MiB), but Ollama could also discover GPU 0.
- `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_QUEUE=20`, `OLLAMA_FLASH_ATTENTION=true`, `OLLAMA_KEEP_ALIVE=1h`.
- `/api/ps` showed only bge-m3 loaded; a baseline `/api/embed` returned 1024 dimensions.

## Change
Change only `CUDA_VISIBLE_DEVICES` to the physical GPU 1 UUID. Preserve every other systemd override line. Restart the Ollama service to apply the environment.

Rollback: restore the previous `CUDA_VISIBLE_DEVICES=0,1` value and restart Ollama. Do not alter Production containers.

## Verification
- Check systemd effective environment.
- Confirm `ollama ps` and embedding request work.
- Map Ollama runner PID to GPU UUID with `nvidia-smi`.
- Confirm no Ollama process is allocated on GPU 0.
- Check DEV and E2E health and their GPU UUID visibility.

## Execution evidence — 2026-12-24

- Backup of the original systemd drop-in is stored at `/mnt/data_storage/feyes-audit/WP-FEYES-GPU-ISOLATION-01-20261224/override.conf.before`; original SHA-256 is recorded alongside it.
- Changed only `CUDA_VISIBLE_DEVICES` from `0,1` to `GPU-94964985-6856-b2de-f73e-07e6c2da86a2`.
- Restarted `ollama.service`; service returned `active`.
- Effective environment preserves `OLLAMA_KEEP_ALIVE=1h`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_QUEUE=20`, `OLLAMA_FLASH_ATTENTION=true` and other existing settings.
- Post-restart `/api/embed` returned a 1024-dimensional embedding successfully.
- `nvidia-smi` showed Ollama `llama-server` only on GPU 1 (about 944 MiB); GPU 0 had no Ollama process.
- DEV and E2E both remained healthy; both remain pinned to GPU 1.
- The Ollama service restart briefly interrupted the local embedding endpoint; the endpoint recovered and passed the post-restart request.
