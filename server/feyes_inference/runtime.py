"""CUDA runtime guards and conservative per-process resource controls."""
from __future__ import annotations


def configure_device(torch, device: str, expected_uuid: str | None, memory_fraction: float) -> dict:
    if not 0.05 <= memory_fraction <= 0.90:
        raise ValueError("GPU memory fraction must be between 0.05 and 0.90")
    target = torch.device(device)
    if target.type != "cuda":
        return {"device": str(target), "device_uuid": None, "gpu_memory_fraction": None}
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is unavailable in this runtime")
    index = target.index if target.index is not None else torch.cuda.current_device()
    properties = torch.cuda.get_device_properties(index)
    actual_uuid = str(getattr(properties, "uuid", "")).lower()
    if not expected_uuid:
        raise RuntimeError("CUDA requires --device-uuid to prevent running on the wrong physical GPU")
    normalize = lambda value: value.lower().removeprefix("gpu-").replace("-", "")
    if normalize(actual_uuid) != normalize(expected_uuid):
        raise RuntimeError(f"CUDA UUID mismatch: expected {expected_uuid}, runtime exposes {actual_uuid or 'unknown'}")
    torch.cuda.set_per_process_memory_fraction(memory_fraction, index)
    # Enable TF32 for eligible FP32 convolutions/matmul; AMP remains opt-in.
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True
    return {"device": f"cuda:{index}", "device_uuid": actual_uuid, "gpu_memory_fraction": memory_fraction}
