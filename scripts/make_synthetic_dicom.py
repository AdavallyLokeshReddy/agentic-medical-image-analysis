"""Create two tiny synthetic CT DICOM slices for the Lean v1 demo.

No patient data is used. Run from the repository root:
    python scripts/make_synthetic_dicom.py
"""

import sys
from pathlib import Path

import numpy as np
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

STUDY_UID = "1.2.826.0.1.3680043.8.498.1001"
SERIES_UID = "1.2.826.0.1.3680043.8.498.1002"
OUT = Path("demo-data")


def write_slice(path: Path, instance: int, z: float, value: int) -> None:
    sop_uid = generate_uid()
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = CTImageStorage
    meta.MediaStorageSOPInstanceUID = sop_uid
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    meta.ImplementationClassUID = generate_uid()

    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID = CTImageStorage
    ds.SOPInstanceUID = sop_uid
    ds.Modality = "CT"
    # Explicit synthetic markers: the public demo rejects DICOM files with
    # patient-identifying fields unless they carry SYNTHETIC markers.
    ds.PatientName = "SYNTHETIC^DEMO"
    ds.PatientID = "SYNTHETIC-DEMO"
    ds.StudyInstanceUID = STUDY_UID
    ds.SeriesInstanceUID = SERIES_UID
    ds.SeriesDescription = "Synthetic Lean v1 demo series"
    ds.InstanceNumber = instance
    ds.ImagePositionPatient = [0.0, 0.0, z]
    ds.PixelSpacing = [0.5, 0.5]
    ds.SliceThickness = 1.0
    ds.Rows = 4
    ds.Columns = 4
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 1
    ds.RescaleSlope = 1
    ds.RescaleIntercept = 0
    ds.PixelData = np.full((4, 4), value, dtype=np.int16).tobytes()
    ds.save_as(path, enforce_file_format=True)


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT
    out.mkdir(parents=True, exist_ok=True)
    write_slice(out / "slice-1.dcm", 1, 0.0, 40)
    write_slice(out / "slice-2.dcm", 2, 1.0, 50)
    print(f"Wrote synthetic DICOM slices to {out}/")


if __name__ == "__main__":
    main()
