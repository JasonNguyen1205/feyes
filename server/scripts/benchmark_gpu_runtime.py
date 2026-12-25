#!/usr/bin/env python3
"""Synthetic CUDA throughput benchmark; does not load trained weights or project images."""
from __future__ import annotations
import argparse
import json
import statistics
import time


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', default='cuda:0')
    parser.add_argument('--expected-uuid', required=True)
    parser.add_argument('--batches', default='1,4,8,16')
    parser.add_argument('--warmup', type=int, default=8)
    parser.add_argument('--iterations', type=int, default=35)
    args = parser.parse_args()

    import torch
    from torchvision.models import mobilenet_v2

    if not torch.cuda.is_available():
        raise SystemExit('CUDA is unavailable')
    device = torch.device(args.device)
    props = torch.cuda.get_device_properties(device)
    actual = str(props.uuid).lower().replace('gpu-', '').replace('-', '')
    expected = args.expected_uuid.lower().replace('gpu-', '').replace('-', '')
    if actual != expected:
        raise SystemExit(f'GPU UUID mismatch: expected {args.expected_uuid}, got {props.uuid}')

    torch.backends.cudnn.benchmark = True
    model = mobilenet_v2(weights=None).features.to(device).eval()
    results = []
    for amp in (False, True):
        for batch in (int(x) for x in args.batches.split(',')):
            if batch < 1:
                raise SystemExit('batch sizes must be positive')
            inputs = torch.randn(batch, 3, 224, 224, device=device)
            with torch.inference_mode():
                for _ in range(args.warmup):
                    with torch.autocast(device_type='cuda', dtype=torch.float16, enabled=amp):
                        output = model(inputs)
                torch.cuda.synchronize()
                torch.cuda.reset_peak_memory_stats(device)
                samples = []
                for _ in range(args.iterations):
                    start = time.perf_counter()
                    with torch.autocast(device_type='cuda', dtype=torch.float16, enabled=amp):
                        output = model(inputs)
                    torch.cuda.synchronize()
                    samples.append((time.perf_counter() - start) * 1000)
            ordered = sorted(samples)
            p50 = statistics.median(ordered)
            p95 = ordered[min(len(ordered) - 1, int(.95 * (len(ordered) - 1)))]
            results.append({
                'amp_fp16': amp,
                'batch': batch,
                'p50_ms': round(p50, 3),
                'p95_ms': round(p95, 3),
                'images_per_second': round(batch / (p50 / 1000), 1),
                'peak_allocated_mib': round(torch.cuda.max_memory_allocated(device) / 2**20, 1),
            })
    print(json.dumps({
        'benchmark': 'synthetic_mobilenet_v2_features',
        'weights': 'none_random_initialization',
        'input': 'NCHW RGB 224x224 float32',
        'torch': torch.__version__,
        'cuda': torch.version.cuda,
        'gpu': props.name,
        'gpu_uuid': str(props.uuid),
        'warmup': args.warmup,
        'iterations': args.iterations,
        'results': results,
    }, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
