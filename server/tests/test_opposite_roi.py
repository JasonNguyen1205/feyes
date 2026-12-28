"""Regression tests for the opt-in opposite/different Compare ROI mode."""

import os
import sys
import unittest
from unittest.mock import patch

import numpy as np

SERVER_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SERVER_ROOT not in sys.path:
    sys.path.insert(0, SERVER_ROOT)

from src import roi


class TestComparisonModeNormalization(unittest.TestCase):
    def test_legacy_roi_defaults_to_match(self):
        normalized = roi.normalize_roi(
            (1, 2, (0, 0, 8, 8), 305, 1200, 0.8, "opencv", 0, 1, None, None, None)
        )
        self.assertEqual(normalized[12], "match")

    def test_extended_roi_preserves_different_mode(self):
        normalized = roi.normalize_roi(
            (1, 2, (0, 0, 8, 8), 305, 1200, 0.8, "opencv", 0, 1, None, None, None, "different")
        )
        self.assertEqual(normalized[11], None)
        self.assertEqual(normalized[12], "different")

    def test_object_roi_preserves_different_mode(self):
        normalized = roi.normalize_roi({
            "idx": 1,
            "type": 2,
            "coords": [0, 0, 8, 8],
            "focus": 305,
            "exposure": 1200,
            "ai_threshold": 0.8,
            "feature_method": "opencv",
            "comparison_mode": "different",
        })
        self.assertEqual(normalized[12], "different")

    def test_invalid_mode_is_not_interpreted_as_different(self):
        normalized = roi.normalize_roi({
            "idx": 1,
            "type": 2,
            "coords": [0, 0, 8, 8],
            "comparison_mode": "unexpected",
        })
        # Runtime pass/fail helper treats unsupported values as the legacy mode.
        self.assertEqual(normalized[12], "unexpected")
        self.assertTrue(roi.is_comparison_passed("Match", normalized[12]))
        self.assertFalse(roi.is_comparison_passed("Different", normalized[12]))

    def test_pass_fail_uses_expected_relationship(self):
        self.assertTrue(roi.is_comparison_passed("Match", "match"))
        self.assertFalse(roi.is_comparison_passed("Different", "match"))
        self.assertTrue(roi.is_comparison_passed("Different", "different"))
        self.assertFalse(roi.is_comparison_passed("Match", "different"))
        self.assertFalse(roi.is_comparison_passed("NoGoldenSamples", "different"))
        self.assertFalse(roi.is_comparison_passed("NoCaptureFeatures", "different"))
        self.assertFalse(roi.is_comparison_passed("NoCaptureFeatures", "match"))


class TestOppositeComparisonProcessing(unittest.TestCase):
    def setUp(self):
        self.capture = np.full((8, 8, 3), 80, dtype=np.uint8)
        self.golden = np.full((8, 8, 3), 120, dtype=np.uint8)

    def run_compare(self, similarities, golden_paths=None, golden_images=None, mode="different"):
        golden_paths = golden_paths if golden_paths is not None else [
            "/fake/roi/best_golden.jpg",
            "/fake/roi/other_golden.jpg",
        ]
        golden_images = golden_images if golden_images is not None else [
            self.golden.copy() for _ in golden_paths
        ]
        with (
            patch.object(roi, "get_golden_roi_dir", return_value="config/products/test/golden_rois/roi_1"),
            patch.object(roi.glob, "glob", return_value=golden_paths),
            patch.object(roi.cv2, "imread", side_effect=golden_images),
            patch.object(roi, "normalize_illumination", side_effect=lambda image: image),
            patch.object(roi, "extract_features_from_array", return_value=np.array([1.0])),
            patch.object(roi, "cosine_similarity", side_effect=similarities) as similarity_mock,
            patch.object(roi, "update_best_golden_image") as promote_mock,
        ):
            result = roi.process_compare_roi(
                self.capture, 0, 0, 8, 8, 1,
                ai_threshold=0.8,
                feature_method="opencv",
                product_name="test",
                comparison_mode=mode,
            )
        return result, similarity_mock, promote_mock

    def test_passes_when_all_readable_goldens_are_different(self):
        result, similarity_mock, promote_mock = self.run_compare([0.2, 0.6])
        self.assertEqual(result[6], "Different")
        self.assertEqual(result[7], (0, 255, 0))
        self.assertAlmostEqual(result[8], 0.6)
        self.assertEqual(similarity_mock.call_count, 2)
        promote_mock.assert_not_called()

    def test_fails_when_any_golden_matches_and_checks_all_samples(self):
        result, similarity_mock, promote_mock = self.run_compare([0.95, 0.1])
        self.assertEqual(result[6], "Match")
        self.assertEqual(result[7], (0, 0, 255))
        self.assertAlmostEqual(result[8], 0.95)
        self.assertEqual(similarity_mock.call_count, 2)
        promote_mock.assert_not_called()

    def test_capture_without_features_never_passes_different_mode(self):
        with (
            patch.object(roi, "get_golden_roi_dir", return_value="config/products/test/golden_rois/roi_1"),
            patch.object(roi.glob, "glob", return_value=["/fake/roi/golden.jpg"]),
            patch.object(roi.cv2, "imread", return_value=self.golden.copy()),
            patch.object(roi, "normalize_illumination", side_effect=lambda image: image),
            patch.object(roi, "extract_features_from_array", return_value=np.zeros(32, dtype=np.float32)),
            patch.object(roi, "update_best_golden_image") as promote_mock,
        ):
            result = roi.process_compare_roi(
                np.zeros_like(self.capture), 0, 0, 8, 8, 1,
                ai_threshold=0.8, feature_method="opencv",
                product_name="test", comparison_mode="different",
            )
        self.assertEqual(result[6], "NoCaptureFeatures")
        self.assertFalse(roi.is_comparison_passed(result[6], "different"))
        promote_mock.assert_not_called()

    def test_golden_without_features_is_not_usable_evidence(self):
        with (
            patch.object(roi, "get_golden_roi_dir", return_value="config/products/test/golden_rois/roi_1"),
            patch.object(roi.glob, "glob", return_value=["/fake/roi/golden.jpg"]),
            patch.object(roi.cv2, "imread", return_value=self.golden.copy()),
            patch.object(roi, "normalize_illumination", side_effect=lambda image: image),
            patch.object(
                roi, "extract_features_from_array",
                side_effect=[np.ones(32, dtype=np.float32), np.zeros(32, dtype=np.float32)]
            ),
            patch.object(roi, "update_best_golden_image") as promote_mock,
        ):
            result = roi.process_compare_roi(
                self.capture, 0, 0, 8, 8, 1,
                ai_threshold=0.8, feature_method="opencv",
                product_name="test", comparison_mode="different",
            )
        self.assertEqual(result[6], "NoGoldenSamples")
        self.assertFalse(roi.is_comparison_passed(result[6], "different"))
        promote_mock.assert_not_called()

    def test_no_readable_golden_samples_never_passes(self):
        result, _, promote_mock = self.run_compare(
            [],
            golden_paths=["/fake/roi/best_golden.jpg"],
            golden_images=[None],
        )
        self.assertEqual(result[6], "NoGoldenSamples")
        self.assertEqual(result[7], (0, 0, 255))
        self.assertEqual(result[8], 0.0)
        promote_mock.assert_not_called()

    def test_default_match_mode_retains_existing_match_behavior(self):
        result, _, _ = self.run_compare([0.95], golden_paths=["/fake/roi/best_golden.jpg"], mode="match")
        self.assertEqual(result[6], "Match")
        self.assertEqual(result[7], (0, 255, 0))


class TestInspectionDispatch(unittest.TestCase):
    def test_dispatch_passes_comparison_mode_to_processor(self):
        from src.inspection import process_roi
        roi_config = (
            4, 2, (0, 0, 8, 8), 305, 1200, 0.8, "opencv", 0, 1,
            None, None, None, "different"
        )
        image = np.zeros((8, 8, 3), dtype=np.uint8)
        with patch("src.inspection.process_compare_roi", return_value="processed") as processor:
            result = process_roi(roi_config, image, "test-product")
        self.assertEqual(result, "processed")
        self.assertEqual(processor.call_args.args[-1], "different")

    def test_legacy_roi_dispatch_defaults_to_match(self):
        from src.inspection import process_roi
        roi_config = (4, 2, (0, 0, 8, 8), 305, 1200, 0.8, "opencv", 0, 1, None, None, None)
        image = np.zeros((8, 8, 3), dtype=np.uint8)
        with patch("src.inspection.process_compare_roi", return_value="processed") as processor:
            process_roi(roi_config, image, "test-product")
        self.assertEqual(processor.call_args.args[-1], "match")


class TestInspectionPassAggregation(unittest.TestCase):
    def test_is_roi_passed_respects_different_mode(self):
        from src.inspection import is_roi_passed
        match_result = (1, 2, None, None, [0, 0, 8, 8], "Compare", "Match", (0, 0, 255), 0.95, 0.8)
        different_result = (1, 2, None, None, [0, 0, 8, 8], "Compare", "Different", (0, 255, 0), 0.4, 0.8)
        no_golden_result = (1, 2, None, None, [0, 0, 8, 8], "Compare", "NoGoldenSamples", (0, 0, 255), 0.0, 0.8)
        self.assertTrue(is_roi_passed(match_result))
        self.assertFalse(is_roi_passed(match_result, "different"))
        self.assertTrue(is_roi_passed(different_result, "different"))
        self.assertFalse(is_roi_passed(different_result))
        self.assertFalse(is_roi_passed(no_golden_result, "different"))


if __name__ == "__main__":
    unittest.main()
