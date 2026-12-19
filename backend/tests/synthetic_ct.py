"""Small synthetic fixtures for model-wrapper tests.

These fixtures deliberately contain no patient data and no trained weights.
They exercise DICOM preprocessing, wrapper schemas, postprocessing and
governance plumbing only; they do not measure model accuracy.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pydicom
import torch
from monai.transforms import (
    Compose,
    EnsureChannelFirst,
    EnsureType,
    Orientation,
    ScaleIntensityRange,
)
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

from tools.lung_nodule_detection import LungNoduleDetectionTool


STUDY_UID = "1.2.826.0.1.3680043.10.543.1"
SERIES_UID = "1.2.826.0.1.3680043.10.543.2"


def write_synthetic_chest_ct(
    directory: Path,
    *,
    slices: int = 8,
    rows: int = 32,
    columns: int = 32,
) -> Path:
    """Write a tiny, valid chest-CT DICOM series and return its directory."""
    directory.mkdir(parents=True, exist_ok=True)
    yy, xx = np.mgrid[0:rows, 0:columns]

    for index in range(slices):
        # Stored values become approximately -1000..200 HU after the
        # RescaleIntercept below. A bright synthetic blob moves slightly
        # between slices so ordering/geometry mistakes are observable.
        stored = ((xx * 7 + yy * 11 + index * 13) % 900).astype(np.uint16)
        stored[10:18, 12:20] += 300

        meta = FileMetaDataset()
        meta.MediaStorageSOPClassUID = CTImageStorage
        meta.MediaStorageSOPInstanceUID = generate_uid()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian

        ds = Dataset()
        ds.file_meta = meta
        ds.SOPClassUID = CTImageStorage
        ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
        ds.Modality = "CT"
        ds.BodyPartExamined = "CHEST"
        ds.StudyInstanceUID = STUDY_UID
        ds.SeriesInstanceUID = SERIES_UID
        ds.InstanceNumber = index + 1
        ds.Rows = rows
        ds.Columns = columns
        ds.PixelSpacing = [0.703125, 0.703125]
        ds.SliceThickness = 1.25
        ds.ImagePositionPatient = [10.0, 20.0, 30.0 + index * 1.25]
        ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
        ds.RescaleSlope = 1.0
        ds.RescaleIntercept = -1024.0
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.BitsAllocated = 16
        ds.BitsStored = 16
        ds.HighBit = 15
        ds.PixelRepresentation = 0
        ds.PixelData = stored.tobytes()
        ds.save_as(directory / f"slice-{index:03d}.dcm", enforce_file_format=True)

    return directory


class _FakeRetinaNetInferer:
    """Return deterministic detections in the real detector schema."""

    def __call__(self, model_input, network):
        assert model_input.ndim == 5
        assert model_input.shape[1] == 1
        return [
            {
                "box": torch.tensor(
                    [
                        [4.0, 5.0, 2.0, 12.0, 15.0, 6.0],
                        [16.0, 16.0, 3.0, 24.0, 25.0, 7.0],
                    ],
                    dtype=torch.float32,
                ),
                "label": torch.tensor([0, 0], dtype=torch.int64),
                "label_scores": torch.tensor([0.91, 0.73], dtype=torch.float32),
            }
        ]


def build_fake_lung_tool() -> LungNoduleDetectionTool:
    """Build the real wrapper with a fake network/inferer and no weights.

    The synthetic series is already at the bundle target spacing, so the
    fake preprocessing omits only MONAI's Spacing resampling step. Channel,
    orientation, intensity scaling and the complete real box postprocessing
    sequence still run.
    """
    tool = object.__new__(LungNoduleDetectionTool)
    tool.bundle_dir = Path("models/monai/lung_nodule_ct_detection").resolve()
    tool.config_path = tool.bundle_dir / "configs" / "inference.json"
    tool.checkpoint_path = tool.bundle_dir / "models" / "model.pt"
    tool.device = torch.device("cpu")
    tool.network = torch.nn.Identity()
    tool.detector = None
    tool.inferer = _FakeRetinaNetInferer()
    tool.preprocessing = Compose(
        [
            EnsureChannelFirst(channel_dim="no_channel"),
            Orientation(axcodes="RAS"),
            ScaleIntensityRange(
                a_min=-1024.0,
                a_max=300.0,
                b_min=0.0,
                b_max=1.0,
                clip=True,
            ),
            EnsureType(),
        ]
    )
    tool.postprocessing = tool._configure_postprocessing()
    return tool
