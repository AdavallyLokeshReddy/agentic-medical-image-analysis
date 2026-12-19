"""Lean v1 workflow tests: synthetic DICOM, stub ICH tool, isolated DB."""

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main
from database.connection import get_db
from database.models import Base
from database.repository import MedicalCaseRepository
from tests.test_api_endpoints import create_case, upload_series
from tools.base import MedicalAITool
from workflow_service import StubICHTool


class FailingICHTool(MedicalAITool):
    name = "ich_detection"
    description = "Failing test tool."
    MODEL_VERSION = "failing-stub"

    def run(self, input_data):
        raise RuntimeError("synthetic tool failure")


@pytest.fixture()
def workflow(tmp_path, monkeypatch):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(main, "UPLOAD_DIR", upload_dir)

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
        with TestClient(main.app) as client:
            yield client, testing_session
    finally:
        main.app.dependency_overrides.pop(get_db, None)
        main.app.dependency_overrides.pop(main.get_ich_tool, None)


def _repo(session_factory):
    return MedicalCaseRepository(session_factory())


def test_analyze_persists_evidence_verification_report_review_and_audit(workflow):
    client, session_factory = workflow
    case_id = create_case(client)
    upload_series(client, case_id)

    response = client.post(f"/cases/{case_id}/analyze", json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "requires_review"
    assert body["human_review_required"] is True
    assert body["verification"]["status"] == "passed"
    assert body["report"]["status"] == "draft"
    assert body["review"]["status"] == "pending"
    assert body["review"]["reviewer_id"] is None
    assert body["review"]["decision"] is None

    repo = _repo(session_factory)
    assert repo.get_case(case_id).status == "requires_review"
    assert [row.source_type for row in repo.list_evidence(case_id)] == ["ich_detection"]
    assert repo.latest_report(case_id).report_id == body["report"]["report_id"]
    review = repo.latest_human_review(case_id)
    assert review.report_id == body["report"]["report_id"]
    assert review.status == "pending"
    assert review.reviewer_id is None
    assert [event.action for event in repo.list_audit_events(case_id)] == [
        "case_created",
        "dicom_uploaded",
        "analysis_completed",
        "verification_recorded",
        "report_created",
    ]


def test_analyze_unknown_case_404_and_repeat_409(workflow):
    client, _ = workflow
    assert client.post("/cases/CASE-9999/analyze", json={}).status_code == 404

    case_id = create_case(client)
    assert client.post(f"/cases/{case_id}/analyze", json={}).status_code == 409
    upload_series(client, case_id)
    assert client.post(f"/cases/{case_id}/analyze", json={}).status_code == 200
    assert client.post(f"/cases/{case_id}/analyze", json={}).status_code == 409


def test_analyze_model_unavailable_503_leaves_uploaded(workflow):
    client, session_factory = workflow
    case_id = create_case(client)
    upload_series(client, case_id)

    def unavailable():
        raise HTTPException(status_code=503, detail="model unavailable")

    main.app.dependency_overrides[main.get_ich_tool] = unavailable
    response = client.post(f"/cases/{case_id}/analyze", json={})

    assert response.status_code == 503
    repo = _repo(session_factory)
    assert repo.get_case(case_id).status == "uploaded"
    assert repo.list_evidence(case_id) == []
    assert repo.latest_report(case_id) is None


def test_analyze_tool_failure_leaves_uploaded_without_partials(workflow):
    client, session_factory = workflow
    case_id = create_case(client)
    upload_series(client, case_id)
    main.app.dependency_overrides[main.get_ich_tool] = lambda: FailingICHTool()

    response = client.post(f"/cases/{case_id}/analyze", json={})

    assert response.status_code == 500
    repo = _repo(session_factory)
    assert repo.get_case(case_id).status == "uploaded"
    assert repo.list_evidence(case_id) == []
    assert repo.list_verifications(case_id) == []
    assert repo.latest_report(case_id) is None
    assert repo.list_human_reviews(case_id) == []
    assert [event.action for event in repo.list_audit_events(case_id)] == [
        "case_created",
        "dicom_uploaded",
    ]


def test_create_upload_analyze_report_review_and_audit_end_to_end(workflow):
    client, _ = workflow
    case_id = create_case(client)
    upload_series(client, case_id)
    analyzed = client.post(f"/cases/{case_id}/analyze", json={})
    assert analyzed.status_code == 200, analyzed.text
    body = analyzed.json()

    reloaded = client.get(f"/cases/{case_id}/analysis")
    assert reloaded.status_code == 200, reloaded.text
    assert reloaded.json()["detection_result"]["prediction"]["any_probability"] == 0.91
    assert reloaded.json()["review"]["status"] == "pending"

    report = client.get(f"/cases/{case_id}/report")
    assert report.status_code == 200
    assert report.json()["report_id"] == body["report"]["report_id"]

    started = client.post(f"/cases/{case_id}/review/start", json={})
    assert started.status_code == 200, started.text
    assert started.json()["started_at"] is not None

    # Modify/reject need a reason; a failed attempt leaves review pending.
    rejected_without_reason = client.post(
        f"/cases/{case_id}/review/reject",
        json={"reviewer_id": "reviewer-1"},
    )
    assert rejected_without_reason.status_code == 400

    accepted = client.post(
        f"/cases/{case_id}/review/accept",
        json={
            "reviewer_id": "reviewer-1",
            "comments": ["Reviewed synthetic demo output."],
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "completed"
    assert accepted.json()["decision"] == "accept"
    assert client.get(f"/cases/{case_id}").json()["status"] == "completed"

    audit = client.get(f"/cases/{case_id}/audit")
    assert audit.status_code == 200
    assert [event["action"] for event in audit.json()["events"]] == [
        "case_created",
        "dicom_uploaded",
        "analysis_completed",
        "verification_recorded",
        "report_created",
        "human_review_started",
        "human_review_completed",
    ]
