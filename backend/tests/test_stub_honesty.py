"""Stub honesty: the demo stub must never cite slices that do not exist.

``slice_index`` is 0-based, matching the real ICH tool's supporting-slice
evidence (indices from ``np.where`` over the slice axis). A 1-slice volume
therefore has exactly one citable slice: index 0. Synthetic volumes only.
"""

import numpy as np

from workflow_service import StubICHTool


def _run(slice_count: int) -> dict:
    volume = np.zeros((slice_count, 4, 4), dtype=np.float32)
    return StubICHTool().run({"volume": volume})


def test_stub_one_slice_volume_cites_only_slice_zero():
    result = _run(1)

    assert result["series"]["slice_count"] == 1
    assert result["series"]["supporting_slices"] == [
        {"slice_index": 0, "probability": 0.88}
    ]
    assert all(
        item["slice_index"] < result["series"]["slice_count"]
        for item in result["series"]["supporting_slices"]
    )
    # Still labelled as a stub, never as a model prediction.
    assert result["evidence"]["model"] == "demo-stub"
    assert any("not a model prediction" in warning for warning in result["warnings"])


def test_stub_multi_slice_volume_keeps_both_supporting_slices():
    for slice_count in (2, 5):
        result = _run(slice_count)

        assert result["series"]["slice_count"] == slice_count
        assert result["series"]["supporting_slices"] == [
            {"slice_index": 0, "probability": 0.88},
            {"slice_index": 1, "probability": 0.91},
        ]
        assert all(
            0 <= item["slice_index"] < slice_count
            for item in result["series"]["supporting_slices"]
        )
