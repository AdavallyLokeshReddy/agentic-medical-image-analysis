"""Public-demo safety tests: auto-deidentify, case cap, payload bounds.

Synthetic DICOM only. Demo mode is DEMO_STUB_ICH=1 (the Render demo);
outside demo mode uploads are unchanged.
"""

from io import BytesIO

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main
from database.connection import get_db
from database.models import Base
from tests.test_api_endpoints import STUDY_UID, SERIES_UID, create_case
from workflow_service import StubICHTool


def make_dicom_bytes(patient_name=None, patient_id=None, **extra):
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
    ds.StudyInstanceUID = STUDY_UID
    ds.SeriesInstanceUID = SERIES_UID
    ds.SeriesDescription = "Synthetic CT test series"
    if patient_name is not None:
        ds.PatientName = patient_name
    if patient_id is not None:
        ds.PatientID = patient_id
    for key, value in extra.items():
        setattr(ds, key, value)
    ds.InstanceNumber = 1
    ds.ImagePositionPatient = [0.0, 0.0, 0.0]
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
    ds.PixelData = np.full((4, 4), 40, dtype=np.int16).tobytes()

    buffer = BytesIO()
    ds.save_as(buffer, enforce_file_format=True)
    return buffer.getvalue()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(main, "UPLOAD_DIR", upload_dir)
    monkeypatch.setenv("DEMO_STUB_ICH", "1")
    monkeypatch.delenv("MAX_CASES", raising=False)

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = override_get_db
    main.app.dependency_overrides[main.get_ich_tool] = lambda: StubICHTool()
    try:
        with TestClient(main.app) as test_client:
            yield test_client
    finally:
        main.app.dependency_overrides.pop(get_db, None)
        main.app.dependency_overrides.pop(main.get_ich_tool, None)


def upload(client, case_id, payload):
    return client.post(
        f"/cases/{case_id}/upload",
        files=[("files", ("slice-1.dcm", payload, "application/dicom"))],
    )


def test_demo_auto_deidentifies_real_like_upload(client):
    import pydicom
    case_id = create_case(client)
    response = upload(
        client, case_id,
        make_dicom_bytes(
            patient_name="DOE^JOHN", patient_id="MRN-123",
            PatientBirthDate="19800101", AccessionNumber="ACC-9",
            InstitutionName="Secret Hospital",
            ReferringPhysicianName="SMITH^JANE",
        ),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deidentified"] is True
    assert "PatientName" in body["deidentified_fields"]
    assert "DOE" not in response.text and "MRN-123" not in response.text
    stored = list(main.UPLOAD_DIR.rglob("*.dcm"))
    assert stored, "de-identified file should be stored"
    ds = pydicom.dcmread(str(stored[0]))
    assert str(ds.PatientName) == "ANONYMOUS^DEMO"
    assert str(ds.PatientID) == "ANONYMOUS-DEMO"
    assert not str(getattr(ds, "AccessionNumber", "") or "")
    assert not str(getattr(ds, "InstitutionName", "") or "")
    assert ds.PatientIdentityRemoved == "YES"
    raw = stored[0].read_bytes()
    assert b"DOE" not in raw and b"MRN-123" not in raw
    assert b"Secret Hospital" not in raw
    # Analyze flow still works on the de-identified series.
    analysis = client.post(f"/cases/{case_id}/analyze", json={})
    assert analysis.status_code == 200, analysis.text
    audit = client.get(f"/cases/{case_id}/audit").json()
    events = audit["events"] if isinstance(audit, dict) else audit
    upload_events = [e for e in events if e["action"] == "dicom_uploaded"]
    assert upload_events and upload_events[0]["metadata"]["deidentified"] is True


def test_demo_accepts_synthetic_marker_and_no_identifiers(client):
    case_id = create_case(client)
    response = upload(
        client, case_id,
        make_dicom_bytes(
            patient_name="SYNTHETIC^DEMO", patient_id="SYNTHETIC-DEMO"
        ),
    )
    assert response.status_code == 200, response.text

    other = create_case(client)
    assert upload(client, other, make_dicom_bytes()).status_code == 200


def test_non_demo_upload_unchanged(client, monkeypatch):
    monkeypatch.setenv("DEMO_STUB_ICH", "0")
    case_id = create_case(client)
    response = upload(
        client, case_id,
        make_dicom_bytes(patient_name="DOE^JOHN", patient_id="MRN-123"),
    )
    assert response.status_code == 200, response.text


def test_case_cap_returns_429_and_history_still_works(client, monkeypatch):
    monkeypatch.setenv("MAX_CASES", "2")
    create_case(client)
    create_case(client)
    response = client.post("/cases")
    assert response.status_code == 429
    assert "limit" in response.json()["detail"].lower()
    history = client.get("/cases")
    assert history.status_code == 200
    assert history.json()["total"] == 2


def test_review_request_bounds():
    with pytest.raises(ValidationError):
        main.ReviewRequest(reviewer_id="x" * 81)
    with pytest.raises(ValidationError):
        main.ReviewRequest(reason="x" * 501)
    with pytest.raises(ValidationError):
        main.ReviewRequest(comments=["x"] * 21)
    with pytest.raises(ValidationError):
        main.ReviewRequest(comments=["x" * 1001])
    with pytest.raises(ValidationError):
        main.ReviewRequest(modified_observations=[{}] * 51)
    ok = main.ReviewRequest(reviewer_id="reviewer-1", comments=["fine"])
    assert ok.reviewer_id == "reviewer-1"


def test_analyze_error_does_not_leak_exception(client, monkeypatch):
    case_id = create_case(client)
    assert upload(client, case_id, make_dicom_bytes()).status_code == 200

    def boom(*_args, **_kwargs):
        raise RuntimeError("secret-internal-detail")

    monkeypatch.setattr(main, "preprocess_ct_series", boom)
    response = client.post(f"/cases/{case_id}/analyze", json={})
    assert response.status_code == 400
    assert "secret-internal-detail" not in response.text
