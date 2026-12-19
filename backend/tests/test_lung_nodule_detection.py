"""Lung-wrapper tests using synthetic DICOM and fake detector output.

These tests verify preprocessing, geometry, postprocessing, schema and
safety metadata. They do not load trained weights and do not measure
detection accuracy. One explicitly labelled real-weight test remains
skipped until both private weights and a real test series are supplied.
"""

from pathlib import Path

import numpy as np
import pytest

from preprocessing.chest_ct_preprocessing import preprocess_chest_ct_series
from tests.synthetic_ct import build_fake_lung_tool, write_synthetic_chest_ct
from tools.lung_nodule_detection import LungNoduleDetectionTool


REAL_CASE_DIR = Path("uploads/CASE-LUNG-0001/series")
REAL_WEIGHTS = Path("models/monai/lung_nodule_ct_detection/models/model.pt")


@pytest.fixture(scope="module")
def chest_ct(tmp_path_factory):
    series = write_synthetic_chest_ct(
        tmp_path_factory.mktemp("synthetic-chest-ct") / "series"
    )
    return preprocess_chest_ct_series(series)


@pytest.fixture(scope="module")
def cropped_ct(chest_ct):
    """Crop slices 2:6; origin must move to the first cropped slice."""
    start, end = 2, 6
    dataset = chest_ct["datasets"][start]
    return {
        "volume": chest_ct["volume"][start:end],
        "voxel_spacing": chest_ct["voxel_spacing"],
        "image_position_patient": tuple(
            float(v) for v in dataset.ImagePositionPatient
        ),
        "image_orientation_patient": tuple(
            float(v) for v in dataset.ImageOrientationPatient
        ),
    }


@pytest.fixture(scope="module")
def tool():
    return build_fake_lung_tool()


@pytest.fixture(scope="module")
def prediction(tool, cropped_ct):
    return tool.predict(**cropped_ct)


def test_tool_initializes(tool):
    assert tool is not None
    assert tool.network is not None
    assert tool.postprocessing is not None


def test_tool_uses_expected_bundle(tool):
    bundle_path = Path(tool.bundle_dir)
    assert bundle_path.exists()
    assert (bundle_path / "configs" / "inference.json").exists()
    # Synthetic wrapper tests must not silently require private weights.
    assert tool.checkpoint_path == bundle_path / "models" / "model.pt"


def test_preprocessed_test_volume(cropped_ct):
    volume = cropped_ct["volume"]
    assert isinstance(volume, np.ndarray)
    assert volume.shape == (4, 32, 32)
    assert volume.dtype == np.float32
    assert np.isfinite(volume).all()
    assert volume.min() >= -1024.0
    assert volume.max() <= 300.0


def test_voxel_spacing_is_valid(cropped_ct):
    spacing = cropped_ct["voxel_spacing"]
    assert spacing == pytest.approx((0.703125, 0.703125, 1.25))
    assert all(float(value) > 0 for value in spacing)


def test_crop_origin_matches_crop_start(chest_ct, cropped_ct):
    expected = tuple(
        float(v) for v in chest_ct["datasets"][2].ImagePositionPatient
    )
    assert cropped_ct["image_position_patient"] == expected
    assert expected[2] == pytest.approx(32.5)


def test_prediction_is_returned(prediction):
    assert isinstance(prediction["prediction"], list)


def test_prediction_contains_detection_dictionary(prediction):
    detections = prediction["prediction"]
    assert len(detections) == 1
    assert isinstance(detections[0], dict)


def test_prediction_contains_expected_keys(prediction):
    detection = prediction["prediction"][0]
    assert {"box", "label", "label_scores"} <= detection.keys()


def test_prediction_arrays_are_numpy(prediction):
    detection = prediction["prediction"][0]
    for key in ("box", "label", "label_scores"):
        assert isinstance(detection[key], np.ndarray)


def test_prediction_boxes_have_cccwhd_shape(prediction):
    boxes = prediction["prediction"][0]["box"]
    assert boxes.shape == (2, 6)


def test_prediction_lengths_match(prediction):
    detection = prediction["prediction"][0]
    assert len(detection["box"]) == len(detection["label"]) == 2
    assert len(detection["box"]) == len(detection["label_scores"]) == 2


def test_prediction_scores_are_valid(prediction):
    scores = prediction["prediction"][0]["label_scores"]
    assert scores == pytest.approx([0.91, 0.73])
    assert np.isfinite(scores).all()
    assert np.all((scores >= 0.0) & (scores <= 1.0))


def test_prediction_labels_are_valid(prediction):
    labels = prediction["prediction"][0]["label"]
    assert labels.tolist() == [0, 0]
    assert np.all(labels >= 0)


def test_prediction_boxes_are_finite(prediction):
    assert np.isfinite(prediction["prediction"][0]["box"]).all()


def test_prediction_box_dimensions_are_positive(prediction):
    dimensions = prediction["prediction"][0]["box"][:, 3:6]
    assert dimensions.shape == (2, 3)
    assert np.all(dimensions > 0)


def test_synthetic_inference_produces_expected_output_shape(prediction):
    detection = prediction["prediction"][0]
    assert detection["box"].shape[1] == 6
    assert detection["label"].ndim == 1
    assert detection["label_scores"].ndim == 1
    assert prediction["input_shape"] == (4, 32, 32)


def test_tool_metadata_in_prediction(prediction):
    assert prediction["tool_name"] == "lung_nodule_detection"
    assert prediction["tool_version"] == "MONAI-lung_nodule_ct_detection"
    assert prediction["clinical_use"] == "research_demo_only"
    assert prediction["verification_required"] is True


def test_prediction_contains_safety_warnings(prediction):
    warnings = prediction["warnings"]
    assert isinstance(warnings, list) and warnings
    text = " ".join(map(str, warnings)).lower()
    assert "research/demo" in text
    assert "verification" in text
    assert "autonomous" in text


@pytest.mark.skipif(
    not (REAL_WEIGHTS.exists() and REAL_CASE_DIR.exists()),
    reason="genuine real-weight lung inference requires private model.pt and CASE-LUNG-0001 series",
)
def test_real_weight_lung_inference_when_assets_supplied():
    """Opt-in integration check; never faked by the synthetic tests above."""
    result = preprocess_chest_ct_series(REAL_CASE_DIR)
    dataset = result["datasets"][0]
    prediction = LungNoduleDetectionTool().predict(
        volume=result["volume"],
        voxel_spacing=result["voxel_spacing"],
        image_position_patient=tuple(map(float, dataset.ImagePositionPatient)),
        image_orientation_patient=tuple(
            map(float, dataset.ImageOrientationPatient)
        ),
    )
    assert prediction["tool_name"] == "lung_nodule_detection"
    assert isinstance(prediction["prediction"], list)
