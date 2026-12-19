"""API tests for the FastAPI case-workflow endpoints.

The tests use synthetic DICOM slices generated in memory, so they need no
patient data or model weights. Cases and audit events are stored in
PostgreSQL, so these tests need a reachable database (DATABASE_URL) and are
skipped when there is none.

Before each test the tables are emptied. That only happens on a database
whose name ends in "_test" (or when ALLOW_TEST_DB_RESET=1), the same rule
conftest.py uses, so a real database is never touched.
"""

from datetime import datetime
from io import BytesIO

import os

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid
from sqlalchemy import text

import main
from database.connection import SessionLocal, engine
from database.models import Base
from database.repository import MedicalCaseRepository


STUDY_UID = "1.2.826.0.1.3680043.8.498.1001"
SERIES_UID = "1.2.826.0.1.3680043.8.498.1002"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    database_name = engine.url.database or ""

    if not (
        database_name.endswith("_test")
        or os.getenv("ALLOW_TEST_DB_RESET") == "1"
    ):
        pytest.skip(
            "API tests empty the database tables; use a database "
            "whose name ends in _test"
        )

    Base.metadata.create_all(bind=engine)

    table_names = ", ".join(
        table.name for table in Base.metadata.sorted_tables
    )

    with engine.begin() as connection:
        connection.execute(
            text(f"TRUNCATE TABLE {table_names} RESTART IDENTITY CASCADE")
        )

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(main, "UPLOAD_DIR", upload_dir)

    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture()
def repository():
    session = SessionLocal()

    try:
        yield MedicalCaseRepository(session)
    finally:
        session.close()


def make_dicom_bytes(
    *,
    modality="CT",
    study_uid=STUDY_UID,
    series_uid=SERIES_UID,
    instance_number=1,
    z_position=0.0,
    pixel_value=40,
):
    sop_uid = generate_uid()
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = CTImageStorage
    file_meta.MediaStorageSOPInstanceUID = sop_uid
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    file_meta.ImplementationClassUID = generate_uid()

    dataset = Dataset()
    dataset.file_meta = file_meta
    dataset.SOPClassUID = CTImageStorage
    dataset.SOPInstanceUID = sop_uid
    dataset.Modality = modality
    dataset.StudyInstanceUID = study_uid
    dataset.SeriesInstanceUID = series_uid
    dataset.SeriesDescription = "Synthetic CT test series"
    dataset.InstanceNumber = instance_number
    dataset.ImagePositionPatient = [0.0, 0.0, z_position]
    dataset.PixelSpacing = [0.5, 0.5]
    dataset.SliceThickness = 1.0
    dataset.Rows = 4
    dataset.Columns = 4
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 1
    dataset.RescaleSlope = 1
    dataset.RescaleIntercept = 0
    dataset.PixelData = np.full(
        (4, 4), pixel_value, dtype=np.int16
    ).tobytes()

    buffer = BytesIO()
    dataset.save_as(buffer, enforce_file_format=True)
    return buffer.getvalue()


def create_case(client):
    response = client.post("/cases")
    assert response.status_code == 200
    return response.json()["case_id"]


def upload_series(client, case_id):
    files = [
        (
            "files",
            (
                "slice-1.dcm",
                make_dicom_bytes(instance_number=1, z_position=0.0),
                "application/dicom",
            ),
        ),
        (
            "files",
            (
                "slice-2.dcm",
                make_dicom_bytes(
                    instance_number=2, z_position=1.0, pixel_value=50
                ),
                "application/dicom",
            ),
        ),
    ]
    response = client.post(f"/cases/{case_id}/upload", files=files)
    assert response.status_code == 200
    return response.json()


def test_root_and_health(client):
    root = client.get("/")
    assert root.status_code == 200
    assert root.json()["status"] == "running"

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "healthy", "version": "1.0.0"}


def test_create_and_get_case(client):
    case_id = create_case(client)
    assert case_id == "CASE-0001"

    response = client.get(f"/cases/{case_id}")
    assert response.status_code == 200
    case = response.json()
    assert case == {
        "case_id": case_id,
        "name": None,
        "status": "created",
        "created_at": case["created_at"],
        "updated_at": case["updated_at"],
        "selected_series_uid": None,
        "files_uploaded": 0,
    }
    datetime.fromisoformat(case["created_at"])
    datetime.fromisoformat(case["updated_at"])


def test_get_missing_case_returns_404(client):
    response = client.get("/cases/CASE-9999")
    assert response.status_code == 404
    assert "Case not found" in response.json()["detail"]


def test_upload_and_series_endpoints(client):
    case_id = create_case(client)
    uploaded = upload_series(client, case_id)

    assert uploaded["uploaded_count"] == 2
    assert uploaded["series_file_count"] == 2
    assert uploaded["series_instance_uid"] == SERIES_UID
    assert uploaded["files"] == ["slice-1.dcm", "slice-2.dcm"]

    case = client.get(f"/cases/{case_id}")
    assert case.json()["status"] == "uploaded"
    assert case.json()["files_uploaded"] == 2
    assert case.json()["selected_series_uid"] == SERIES_UID

    series = client.get(f"/cases/{case_id}/series")
    assert series.status_code == 200
    assert series.json()["series_count"] == 1
    assert series.json()["series"][0]["slice_count"] == 2
    assert series.json()["series"][0]["selected"] is True


def test_image_info_ct_data_preview_and_series_info(client):
    case_id = create_case(client)
    upload_series(client, case_id)

    image_info = client.get(f"/cases/{case_id}/image-info")
    assert image_info.status_code == 200
    assert image_info.json()["rows"] == 4
    assert image_info.json()["columns"] == 4
    assert image_info.json()["slice_count"] == 2
    assert image_info.json()["pixel_data_available"] is True

    ct_data = client.get(f"/cases/{case_id}/ct-data")
    assert ct_data.status_code == 200
    assert ct_data.json()["volume_shape"] == [2, 4, 4]
    assert ct_data.json()["hu_min"] == 40.0
    assert ct_data.json()["hu_max"] == 50.0

    preview = client.get(f"/cases/{case_id}/preview")
    assert preview.status_code == 200
    assert preview.headers["content-type"] == "image/png"
    assert preview.headers["x-case-id"] == case_id
    assert preview.headers["x-slice-count"] == "2"
    assert preview.content.startswith(b"\x89PNG")

    series_info = client.get(f"/cases/{case_id}/series-info")
    assert series_info.status_code == 200
    assert series_info.json()["series_status"] == "valid"
    assert series_info.json()["volume_shape"] == [2, 4, 4]
    assert series_info.json()["voxel_spacing"] == {
        "slice_spacing_mm": 1.0,
        "row_spacing_mm": 0.5,
        "column_spacing_mm": 0.5,
    }


def test_upload_rejects_non_dicom_extension(client):
    case_id = create_case(client)
    response = client.post(
        f"/cases/{case_id}/upload",
        files=[("files", ("notes.txt", b"not dicom", "text/plain"))],
    )
    assert response.status_code == 400
    assert "Only .dcm files are accepted" in response.json()["detail"]


def test_upload_rejects_non_ct_modality(client):
    case_id = create_case(client)
    response = client.post(
        f"/cases/{case_id}/upload",
        files=[
            (
                "files",
                (
                    "mr.dcm",
                    make_dicom_bytes(modality="MR"),
                    "application/dicom",
                ),
            )
        ],
    )
    assert response.status_code == 400
    assert "not a CT image" in response.json()["detail"]


def test_upload_rejects_mixed_series(client):
    case_id = create_case(client)
    files = [
        (
            "files",
            ("slice-1.dcm", make_dicom_bytes(), "application/dicom"),
        ),
        (
            "files",
            (
                "slice-2.dcm",
                make_dicom_bytes(
                    series_uid="1.2.826.0.1.3680043.8.498.2002",
                    instance_number=2,
                    z_position=1.0,
                ),
                "application/dicom",
            ),
        ),
    ]
    response = client.post(f"/cases/{case_id}/upload", files=files)
    assert response.status_code == 400
    assert "different series" in response.json()["detail"]


def test_series_endpoints_return_404_without_upload(client):
    case_id = create_case(client)
    for path in ("image-info", "ct-data", "preview", "series-info"):
        response = client.get(f"/cases/{case_id}/{path}")
        assert response.status_code == 404
        assert "No DICOM series found" in response.json()["detail"]


def test_duplicate_filename_upload_is_renamed_not_overwritten(client):
    case_id = create_case(client)
    upload_series(client, case_id)

    response = client.post(
        f"/cases/{case_id}/upload",
        files=[
            (
                "files",
                (
                    "slice-1.dcm",
                    make_dicom_bytes(instance_number=3, z_position=2.0),
                    "application/dicom",
                ),
            )
        ],
    )

    assert response.status_code == 200
    assert response.json()["files"] == ["slice-1_1.dcm"]
    assert response.json()["series_file_count"] == 3


def test_create_case_persists_row_and_audit_event(client, repository):
    case_id = create_case(client)

    stored = repository.get_case(case_id)
    assert stored is not None
    assert stored.status == "created"
    assert stored.modality == "CT"
    assert stored.body_region == "head"

    events = repository.list_audit_events(case_id)
    assert [event.action for event in events] == ["case_created"]
    assert events[0].entity_id == case_id
    assert events[0].metadata_json["modality"] == "CT"


def test_case_ids_continue_from_the_database(client):
    first = create_case(client)
    second = create_case(client)

    assert (first, second) == ("CASE-0001", "CASE-0002")


def test_upload_updates_status_and_writes_audit_event(client, repository):
    case_id = create_case(client)
    upload_series(client, case_id)

    assert repository.get_case(case_id).status == "uploaded"

    events = repository.list_audit_events(case_id)
    assert [event.action for event in events] == [
        "case_created",
        "dicom_uploaded",
    ]

    metadata = events[1].metadata_json
    assert metadata["series_instance_uid"] == SERIES_UID
    assert metadata["uploaded_count"] == 2
    assert metadata["files"] == ["slice-1.dcm", "slice-2.dcm"]


def test_failed_upload_does_not_change_status_or_audit(client, repository):
    case_id = create_case(client)

    response = client.post(
        f"/cases/{case_id}/upload",
        files=[("files", ("notes.txt", b"not dicom", "text/plain"))],
    )
    assert response.status_code == 400

    assert repository.get_case(case_id).status == "created"

    events = repository.list_audit_events(case_id)
    assert [event.action for event in events] == ["case_created"]


def test_upload_to_unknown_case_returns_404(client):
    response = client.post(
        "/cases/CASE-9999/upload",
        files=[("files", ("slice-1.dcm", make_dicom_bytes(), "application/dicom"))],
    )

    assert response.status_code == 404
    assert "Case not found" in response.json()["detail"]
