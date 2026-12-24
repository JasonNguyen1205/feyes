"""Regression tests for conservative ROI alignment and provider defaults."""

import cv2
import numpy as np

from src.roi import align_to_golden, normalize_roi


def test_alignment_reduces_error_for_small_translation():
    rng = np.random.default_rng(17)
    golden = rng.integers(0, 256, (320, 420, 3), dtype=np.uint8)
    transform = np.float32([[1, 0, 12], [0, 1, -9]])
    captured = cv2.warpAffine(golden, transform, (420, 320))

    aligned = align_to_golden(captured, golden)

    before = np.mean(np.abs(captured.astype(np.int16) - golden.astype(np.int16)))
    after = np.mean(np.abs(aligned.astype(np.int16) - golden.astype(np.int16)))
    assert after < before * 0.25


def test_alignment_falls_back_for_blank_or_incompatible_crops():
    blank = np.zeros((100, 100, 3), dtype=np.uint8)
    assert align_to_golden(blank, blank) is blank

    captured = np.ones((100, 100, 3), dtype=np.uint8)
    golden = np.ones((80, 100, 3), dtype=np.uint8)
    assert align_to_golden(captured, golden) is captured


def test_legacy_type_two_roi_defaults_remain_mobilenet():
    legacy_rois = [
        [1, 2, [0, 0, 100, 100]],
        [1, 2, [0, 0, 100, 100], 305],
        [1, 2, [0, 0, 100, 100], 305, 3000],
        [1, 2, [0, 0, 100, 100], 305, 3000, 0.9],
    ]
    assert [normalize_roi(roi)[6] for roi in legacy_rois] == ["mobilenet"] * len(legacy_rois)


def test_explicit_ollama_provider_is_preserved():
    roi = [1, 2, [0, 0, 100, 100], 305, 3000, 0.9, "ollama"]
    assert normalize_roi(roi)[6] == "ollama"
