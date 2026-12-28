"""API configuration validation tests for Compare ROI mode."""

import os
import sys

SERVER_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, SERVER_ROOT)
sys.path.insert(0, os.path.join(SERVER_ROOT, "server"))

from simple_api_server import validate_and_normalize_roi_for_save


def base_compare_roi():
    return {
        "idx": 1,
        "type": 2,
        "coords": [0, 0, 100, 100],
        "focus": 305,
        "exposure": 1200,
        "device_location": 1,
        "ai_threshold": 0.8,
        "feature_method": "opencv",
    }


def test_api_defaults_existing_compare_roi_to_match():
    normalized = validate_and_normalize_roi_for_save(base_compare_roi())
    assert normalized["comparison_mode"] == "match"


def test_api_persists_different_mode():
    roi = base_compare_roi()
    roi["comparison_mode"] = "different"
    normalized = validate_and_normalize_roi_for_save(roi)
    assert normalized["comparison_mode"] == "different"


def test_api_rejects_unsupported_comparison_mode():
    roi = base_compare_roi()
    roi["comparison_mode"] = "inverse-ish"
    try:
        validate_and_normalize_roi_for_save(roi)
    except ValueError as exc:
        assert "comparison_mode" in str(exc)
    else:
        raise AssertionError("Unsupported comparison_mode must be rejected")


def test_non_compare_roi_does_not_retain_comparison_mode():
    roi = base_compare_roi()
    roi["type"] = 1
    roi["comparison_mode"] = "different"
    normalized = validate_and_normalize_roi_for_save(roi)
    assert "comparison_mode" not in normalized
