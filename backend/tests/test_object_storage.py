"""Private Backblaze B2/S3 DICOM storage tests with a fake client (no network)."""

import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main
from database.connection import get_db, normalize_database_url
from database.models import Base
from tests.test_api_endpoints import create_case, upload_series
from storage import DicomStorage, _region_from_endpoint
from workflow_service import StubICHTool


class FakeS3:
    def __init__(self):
        self.objects = {}

    def upload_file(self, filename, bucket, key, ExtraArgs=None):
        self.objects[(bucket, key)] = Path(filename).read_bytes()

    def download_file(self, bucket, key, filename):
        Path(filename).write_bytes(self.objects[(bucket, key)])

    def list_objects_v2(self, Bucket, Prefix="", Delimiter=None, ContinuationToken=None):
        keys = sorted(k for (b, k) in self.objects if b == Bucket and k.startswith(Prefix))
        if Delimiter:
            prefixes = sorted({Prefix + k[len(Prefix):].split("/")[0] + "/" for k in keys})
            return {"CommonPrefixes": [{"Prefix": p} for p in prefixes], "IsTruncated": False}
        return {
            "Contents": [
                {
                    "Key": k,
                    "Size": len(self.objects[(Bucket, k)]),
                    "LastModified": datetime(2026, 12, 19, tzinfo=timezone.utc),
                }
                for k in keys
            ],
            "IsTruncated": False,
        }


@pytest.fixture()
def remote_client(tmp_path, monkeypatch):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(main, "UPLOAD_DIR", upload_dir)
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_BUCKET", "private-demo")
    monkeypatch.setenv("S3_ENDPOINT_URL", "https://s3.us-west-004.backblazeb2.com")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    fake = FakeS3()
    monkeypatch.setattr(main, "_storage_client_override", fake)

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = override_get_db
    main.app.dependency_overrides[main.get_ich_tool] = lambda: StubICHTool()
    try:
        with TestClient(main.app) as client:
            yield client, fake, upload_dir
    finally:
        main.app.dependency_overrides.pop(get_db, None)
        main.app.dependency_overrides.pop(main.get_ich_tool, None)


def test_b2_storage_survives_local_filesystem_loss(remote_client):
    client, fake, upload_dir = remote_client
    case_id = create_case(client)
    upload_series(client, case_id)
    assert len(fake.objects) == 2
    assert all(key.startswith(f"cases/{case_id}/series/") for _, key in fake.objects)

    # Simulate Render restart: local disk is wiped, DB + B2 remain.
    shutil.rmtree(upload_dir)
    upload_dir.mkdir()

    case = client.get(f"/cases/{case_id}")
    assert case.status_code == 200, case.text
    assert case.json()["files_uploaded"] == 2
    assert client.get(f"/cases/{case_id}/series").json()["series_count"] == 1
    assert client.get(f"/cases/{case_id}/image-info").status_code == 200
    assert client.get(f"/cases/{case_id}/ct-data").status_code == 200
    preview = client.get(f"/cases/{case_id}/preview")
    assert preview.status_code == 200
    assert preview.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get(f"/cases/{case_id}/series-info").json()["series_status"] == "valid"

    analysis = client.post(f"/cases/{case_id}/analyze", json={})
    assert analysis.status_code == 200, analysis.text
    assert analysis.json()["status"] == "requires_review"
    assert client.get(f"/cases/{case_id}/report").status_code == 200
    assert client.post(f"/cases/{case_id}/review/start", json={}).status_code == 200
    accepted = client.post(
        f"/cases/{case_id}/review/accept", json={"reviewer_id": "reviewer-1"}
    )
    assert accepted.status_code == 200, accepted.text
    history = client.get("/cases", params={"q": case_id}).json()
    assert history["cases"][0]["files_uploaded"] == 2
    audit = client.get(f"/cases/{case_id}/audit").json()
    assert audit["events"][-1]["action"] == "triage_approved"


def test_neon_database_url_normalization():
    url = normalize_database_url(
        "postgresql://user:pass@ep-example-pooler.ap-southeast-1.aws.neon.tech/db"
    )
    assert url.startswith("postgresql+psycopg://")
    assert "sslmode=require" in url
    local = normalize_database_url("postgresql://postgres:pass@localhost:5432/db")
    assert "sslmode" not in local


def test_storage_env_whitespace_is_stripped(tmp_path, monkeypatch):
    # Regression: a trailing newline pasted into Render's AWS_ACCESS_KEY_ID
    # made botocore raise "Invalid header value ... Credential=005...\\n/..."
    # and POST /cases returned 500.
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_BUCKET", " governed-medical-imaging\n")
    monkeypatch.setenv(
        "S3_ENDPOINT_URL", "https://s3.us-east-005.backblazeb2.com\n"
    )
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "005examplekeyid\n")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", " K005examplesecret\n")
    monkeypatch.setenv("AWS_REGION", "us-east-005\n")

    storage = DicomStorage(tmp_path, client=FakeS3())

    assert storage.bucket == "governed-medical-imaging"
    assert storage.endpoint_url == "https://s3.us-east-005.backblazeb2.com"
    assert storage.access_key == "005examplekeyid"
    assert storage.secret_key == "K005examplesecret"
    assert storage.remote is True

    url = normalize_database_url(
        "  postgresql://user:pass@ep-example-pooler.ap-southeast-1.aws.neon.tech/db\n"
    )
    assert url.startswith("postgresql+psycopg://")
    assert url == url.strip()
    assert "sslmode=require" in url


def test_b2_region_derived_from_endpoint():
    assert _region_from_endpoint("https://s3.us-west-004.backblazeb2.com") == "us-west-004"
    assert _region_from_endpoint("https://s3.eu-central-003.backblazeb2.com") == "eu-central-003"
    assert _region_from_endpoint("https://example.com") is None
    assert _region_from_endpoint(None) is None
