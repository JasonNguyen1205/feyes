#!/usr/bin/env python3
"""Measure local Ollama embedding latency with bounded concurrent requests."""
from __future__ import annotations
import argparse
import concurrent.futures
import json
import statistics
import time
import urllib.request


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:11434/api/embed')
    parser.add_argument('--model', default='bge-m3')
    parser.add_argument('--requests', type=int, default=16)
    parser.add_argument('--concurrency', type=int, default=8)
    args = parser.parse_args()
    if args.requests < 1 or args.concurrency < 1:
        raise SystemExit('requests and concurrency must be positive')

    def request(index: int) -> dict:
        payload = json.dumps({'model': args.model, 'input': f'FEYES GPU load probe {index}: industrial component inspection.'}).encode()
        req = urllib.request.Request(args.url, data=payload, headers={'Content-Type': 'application/json'})
        start = time.perf_counter()
        with urllib.request.urlopen(req, timeout=60) as response:
            result = json.load(response)
        if result.get('error'):
            raise RuntimeError(result['error'])
        return {'latency_ms': (time.perf_counter() - start) * 1000, 'dimensions': len(result['embeddings'][0])}

    start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        results = list(pool.map(request, range(args.requests)))
    latencies = sorted(item['latency_ms'] for item in results)
    print(json.dumps({
        'model': args.model,
        'requests': args.requests,
        'concurrency': args.concurrency,
        'dimensions': sorted({item['dimensions'] for item in results}),
        'p50_ms': round(statistics.median(latencies), 2),
        'p95_ms': round(latencies[min(len(latencies) - 1, int(.95 * (len(latencies) - 1)))], 2),
        'max_ms': round(max(latencies), 2),
        'total_s': round(time.perf_counter() - start, 3),
    }, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
