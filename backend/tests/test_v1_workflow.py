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
from agent.case_state import VerificationStatus
from workflow_service import StubICHTool, propose_triage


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
    assert body["triage"]["level"] == "urgent"  # stub probability 0.91
    assert body["triage"]["evidence_ids"] == [body["evidence_id"]]
    assert body["triage"]["verification_status"] == "passed"
    assert body["triage"]["requires_human_approval"] is True
    assert body["triage"]["approval_state"] == "pending_human_approval"
    assert body["triage"]["approved_by"] is None
    assert "not a diagnosis" in body["triage"]["reason"]
    assert body["report"]["triage"][0]["triage_id"] == body["triage"]["triage_id"]
    assert body["report"]["status"] == "draft"
    assert body["review"]["status"] == "pending"
    assert body["review"]["reviewer_id"] is None
    assert body["review"]["decision"] is None

    repo = _repo(session_factory)
    assert repo.get_case(case_id).status == "requires_review"
    assert [row.source_type for row in repo.list_evidence(case_id)] == ["ich_detection"]
    assert repo.latest_report(case_id).report_id == body["report"]["report_id"]
    triage_rows = repo.list_triage(case_id)
    assert len(triage_rows) == 1
    assert triage_rows[0].level == "urgent"
    assert triage_rows[0].approved_by is None
    review = repo.latest_human_review(case_id)
    assert review.report_id == body["report"]["report_id"]
    assert review.status == "pending"
    assert review.reviewer_id is None
    assert [event.action for event in repo.list_audit_events(case_id)] == [
        "case_created",
        "dicom_uploaded",
        "analysis_completed",
        "verification_recorded",
        "triage_proposed",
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
    assert repo.list_triage(case_id) == []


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
    assert repo.list_triage(case_id) == []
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
    assert reloaded.json()["triage"]["level"] == "urgent"
    assert reloaded.json()["triage"]["approval_state"] == "pending_human_approval"
    assert reloaded.json()["report"]["triage"][0]["level"] == "urgent"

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
    assert accepted.json()["triage"]["approval_state"] == "approved"
    assert accepted.json()["triage"]["approved_by"] == "reviewer-1"
    assert accepted.json()["triage"]["approved_at"] is not None
    reloaded_after = client.get(f"/cases/{case_id}/analysis").json()
    assert reloaded_after["triage"]["approval_state"] == "approved"
    assert client.get(f"/cases/{case_id}").json()["status"] == "completed"

    audit = client.get(f"/cases/{case_id}/audit")
    assert audit.status_code == 200
    assert [event["action"] for event in audit.json()["events"]] == [
        "case_created",
        "dicom_uploaded",
        "analysis_completed",
        "verification_recorded",
        "triage_proposed",
        "report_created",
        "human_review_started",
        "human_review_completed",
        "triage_approved",
    ]


@pytest.mark.parametrize(
    ("probability", "status", "failed", "level"),
    [
        (0.20, VerificationStatus.PASSED, [], "routine"),
        (0.50, VerificationStatus.PASSED, [], "priority"),
        (0.79, VerificationStatus.PASSED, [], "priority"),
        (0.80, VerificationStatus.PASSED, [], "urgent"),
        (0.95, VerificationStatus.REQUIRES_REVIEW, [], "escalate"),
        (0.95, VerificationStatus.FAILED, ["schema"], "escalate"),
        (None, VerificationStatus.PASSED, [], "escalate"),
    ],
)
def test_triage_rules_are_deterministic_and_governed(
    probability, status, failed, level
):
    triage = propose_triage(
        case_id="CASE-0001",
        evidence_id="evidence-1",
        any_probability=probability,
        verification_status=status,
        failed_checks=failed,
        warnings=["human review required"],
    )
    assert triage.level.value == level
    assert triage.evidence_ids == ["evidence-1"]
    assert triage.requires_human_approval is True
    assert triage.approved_by is None
    assert "not a diagnosis" in triage.reason


@pytest.mark.parametrize("action", ["modify", "reject"])
def test_modify_or_reject_does_not_approve_triage(workflow, action):
    client, session_factory = workflow
    case_id = create_case(client)
    upload_series(client, case_id)
    assert client.post(f"/cases/{case_id}/analyze", json={}).status_code == 200

    response = client.post(
        f"/cases/{case_id}/review/{action}",
        json={
            "reviewer_id": "reviewer-2",
            "reason": "Draft needs human correction.",
            "modified_observations": (
                [{"observation": "Corrected observation."}]
                if action == "modify"
                else []
            ),
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["triage"]["approval_state"] == f"not_approved_{action}"
    assert response.json()["triage"]["approved_by"] is None
    repo = _repo(session_factory)
    assert repo.list_triage(case_id)[0].approved_by is None
    actions = [event.action for event in repo.list_audit_events(case_id)]
    assert "triage_not_approved" in actions
    assert "triage_approved" not in actions


def test_case_history_named_search_list_and_tomorrow_reload(workflow):
    client, _ = workflow
    named = client.post("/cases", json={"name": "  Morning   demo batch "})
    assert named.status_code == 200, named.text
    assert named.json()["name"] == "Morning demo batch"
    case_id = named.json()["case_id"]
    other_id = create_case(client)  # unnamed, existing no-body flow still works

    upload_series(client, case_id)
    assert client.post(f"/cases/{case_id}/analyze", json={}).status_code == 200
    review = client.post(
        f"/cases/{case_id}/review/accept",
        json={"reviewer_id": "reviewer-history"},
    )
    assert review.status_code == 200, review.text

    # Search by name (case-insensitive), by ID fragment, and by status.
    by_name = client.get("/cases", params={"q": "morning DEMO"})
    assert by_name.status_code == 200, by_name.text
    assert [c["case_id"] for c in by_name.json()["cases"]] == [case_id]
    summary = by_name.json()["cases"][0]
    assert summary["name"] == "Morning demo batch"
    assert summary["status"] == "completed"
    assert summary["files_uploaded"] > 0
    assert summary["triage"]["level"] == "urgent"
    assert summary["triage"]["approval_state"] == "approved"
    assert summary["review"] == {"status": "completed", "decision": "accept"}
    assert summary["report_available"] is True
    assert "clinical_question" not in summary
    assert "report" not in summary

    by_status = client.get("/cases", params={"status": "created"})
    assert [c["case_id"] for c in by_status.json()["cases"]] == [other_id]

    # Newest first + pagination.
    page1 = client.get("/cases", params={"limit": 1, "offset": 0}).json()
    page2 = client.get("/cases", params={"limit": 1, "offset": 1}).json()
    assert page1["total"] == 2 and page1["has_more"] is True
    assert page1["cases"][0]["case_id"] == other_id
    assert page2["cases"][0]["case_id"] == case_id
    assert page2["has_more"] is False

    # Tomorrow simulation: fresh load by ID returns full history.
    reloaded = client.get(f"/cases/{case_id}")
    assert reloaded.json()["name"] == "Morning demo batch"
    analysis = client.get(f"/cases/{case_id}/analysis").json()
    assert analysis["triage"]["approval_state"] == "approved"
    assert client.get(f"/cases/{case_id}/report").status_code == 200
    actions = [
        e["action"]
        for e in client.get(f"/cases/{case_id}/audit").json()["events"]
    ]
    assert actions[-1] == "triage_approved"

    # Validation limits.
    assert client.get("/cases", params={"limit": 0}).status_code == 422
    assert client.get("/cases", params={"limit": 101}).status_code == 422
    assert client.post(
        "/cases", json={"name": "x" * 121}
    ).status_code == 422


def test_upload_limits_reject_excess_files_and_bytes(workflow, monkeypatch):
    client, session_factory = workflow
    case_id = create_case(client)
    files = [
        ("files", ("slice-1.dcm", b"12345", "application/dicom")),
        ("files", ("slice-2.dcm", b"12345", "application/dicom")),
    ]

    monkeypatch.setenv("MAX_UPLOAD_FILES", "1")
    response = client.post(f"/cases/{case_id}/upload", files=files)
    assert response.status_code == 413
    assert "at most 1" in response.json()["detail"]

    monkeypatch.setenv("MAX_UPLOAD_FILES", "512")
    monkeypatch.setenv("MAX_UPLOAD_FILE_BYTES", "4")
    response = client.post(f"/cases/{case_id}/upload", files=files[:1])
    assert response.status_code == 413
    assert "per-file upload limit" in response.json()["detail"]

    monkeypatch.setenv("MAX_UPLOAD_FILE_BYTES", "100")
    monkeypatch.setenv("MAX_UPLOAD_TOTAL_BYTES", "9")
    response = client.post(f"/cases/{case_id}/upload", files=files)
    assert response.status_code == 413
    assert "total upload limit" in response.json()["detail"]
    assert _repo(session_factory).get_case(case_id).status == "created"


def test_upload_limits_ignore_invalid_configuration(monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_FILES", "not-a-number")
    monkeypatch.setenv("MAX_UPLOAD_FILE_BYTES", "0")
    monkeypatch.setenv("MAX_UPLOAD_TOTAL_BYTES", "-1")
    assert main.upload_limits() == (512, 32 * 1024 * 1024, 512 * 1024 * 1024)
