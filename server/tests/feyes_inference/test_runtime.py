import pytest
import torch
from feyes_inference.runtime import configure_device


def test_cpu_runtime_does_not_touch_cuda():
    result = configure_device(torch, 'cpu', None, 0.5)
    assert result == {'device': 'cpu', 'device_uuid': None, 'gpu_memory_fraction': None}


def test_cuda_requires_expected_uuid():
    if not torch.cuda.is_available():
        pytest.skip('CUDA unavailable in test environment')
    with pytest.raises(RuntimeError, match='requires --device-uuid'):
        configure_device(torch, 'cuda:0', None, 0.5)


def test_cuda_rejects_wrong_uuid():
    if not torch.cuda.is_available():
        pytest.skip('CUDA unavailable in test environment')
    with pytest.raises(RuntimeError, match='UUID mismatch'):
        configure_device(torch, 'cuda:0', 'GPU-00000000-0000-0000-0000-000000000000', 0.5)


def test_memory_fraction_bounds():
    with pytest.raises(ValueError, match='between 0.05 and 0.90'):
        configure_device(torch, 'cpu', None, 0.95)
