"""Database-first Lean v1 governed CT workflow.

DICOM files stay on disk. Case, evidence, verification, report, pending
human-review and audit records are written to the database in one
transaction by :func:`analyze_case`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from agent.case_state import (
    CaseModality,
    CaseState,
    EvidenceItem,
    EvidenceProvenance,
    VerificationStatus,
)
from agent.human_review import HumanReview
from agent.orchestrator import AgentOrchestrator
from database.case_persistence import CaseStatePersistence
from database.repository import MedicalCaseRepository
from reporting.structured_report import create_structured_draft_report
from tools.base import MedicalAITool
from tools.registry import ToolMetadata, ToolRegistry


def _event_id(case_id: str, action: str) -> str:
    return f"{case_id}-{action}-{uuid.uuid4().hex[:12]}"


def _audit(
    db: Session,
    case_id: str,
    action: str,
    entity_type: str,
    entity_id: str,
    metadata: dict[str, Any] | None = None,
    *,
    actor_type: str = "system",
    actor_id: str | None = None,
) -> None:
    MedicalCaseRepository(db).add_audit_event(
        event_id=_event_id(case_id, action),
        case_id=case_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        metadata=metadata or {},
    )


def _normalise_tool_result(raw: dict[str, Any], *, slice_count: int) -> dict[str, Any]:
    """Adapt real/stub ICH output to the verifier's expected schema."""

    if not isinstance(raw, dict):
        raise ValueError("ICH tool returned a non-dictionary result.")
    prediction = dict(raw.get("prediction") or {})
    subtypes = prediction.get("subtype_probabilities") or prediction.get("subtypes") or {}
    prediction["subtype_probabilities"] = {
        str(key): float(value) for key, value in subtypes.items()
    }
    if "any_probability" in prediction:
        prediction["any_probability"] = float(prediction["any_probability"])

    evidence = dict(raw.get("evidence") or {})
    series = dict(raw.get("series") or {})
    supporting = evidence.get("supporting_slices") or series.get("supporting_slices") or []
    normalised_supporting = []
    for item in supporting:
        if isinstance(item, dict):
            normalised_supporting.append(
                {
                    "slice_index": int(item.get("slice_index", 0)),
                    "probability": float(item.get("probability", 0.0)),
                }
            )
        else:
            normalised_supporting.append(
                {"slice_index": int(item), "probability": 0.0}
            )

    return {
        **raw,
        "tool": raw.get("tool", "ich_detection"),
        "status": raw.get("status", "completed"),
        "prediction": prediction,
        "evidence": {
            **evidence,
            "metadata": {
                "modality": "CT",
                "body_region": "head",
                **(evidence.get("metadata") or {}),
            },
            "series": {
                "slice_count": int(series.get("slice_count", slice_count)),
                **(evidence.get("series") or {}),
            },
            "supporting_slices": normalised_supporting,
        },
    }


def analyze_case(
    db: Session,
    *,
    case_id: str,
    clinical_question: str,
    tool: MedicalAITool,
    volume,
    voxel_spacing,
    study_uid: str,
    series_uid: str,
    slice_count: int,
) -> dict[str, Any]:
    """Run one governed CT/ICH analysis and commit all records together.

    The caller has already checked that the stored case is ``uploaded``.
    Any exception before the final commit leaves that status unchanged;
    the endpoint rolls the session back.
    """

    case = CaseState(
        case_id=case_id,
        modality=CaseModality.CT,
        body_region="head",
        clinical_question=clinical_question,
    )
    case.metadata.update(
        {
            "modality": "CT",
            "body_region": "head",
            "slice_count": slice_count,
            "voxel_spacing": [float(value) for value in voxel_spacing],
            "study_instance_uid": study_uid,
            "series_instance_uid": series_uid,
        }
    )
    case.add_image(
        {
            "series_instance_uid": series_uid,
            "study_instance_uid": study_uid,
            "slice_count": slice_count,
        }
    )

    registry = ToolRegistry()
    registry.register(
        tool,
        metadata=ToolMetadata(
            supported_modalities=["CT"],
            supported_body_regions=["head", "brain"],
            intended_use="Research/demo ICH detection from head CT.",
            version=getattr(tool, "MODEL_VERSION", "test-stub"),
        ),
    )
    orchestrator = AgentOrchestrator(registry)
    orchestrator.plan(case)
    orchestrator.select_tool(case, "ich_detection")

    raw_result = tool.run({"volume": volume})
    detection_result = _normalise_tool_result(raw_result, slice_count=slice_count)
    verification = orchestrator.verify_analysis(case, detection_result)

    evidence_id = f"{case_id}-ich-{uuid.uuid4().hex[:12]}"
    verification_id = f"{case_id}-verification"
    prediction = detection_result["prediction"]
    any_probability = prediction.get("any_probability")
    supporting = detection_result["evidence"]["supporting_slices"]
    evidence = EvidenceItem(
        evidence_id=evidence_id,
        case_id=case_id,
        evidence_type="ich_detection",
        source=tool.name,
        claim=(
            "ICH research model output requires human review; "
            f"any-hemorrhage probability={any_probability}."
        ),
        output=detection_result,
        confidence=float(any_probability) if any_probability is not None else None,
        series_uid=series_uid,
        supporting_slices=[item["slice_index"] for item in supporting],
        verification_ids=[verification_id],
        provenance=EvidenceProvenance(
            tool_name=tool.name,
            tool_version=getattr(tool, "MODEL_VERSION", "test-stub"),
            model_name=detection_result.get("evidence", {}).get("model"),
            model_version=detection_result.get("evidence", {}).get("model_version"),
            input_references=[series_uid],
            metadata={"study_instance_uid": study_uid},
        ),
        warnings=list(detection_result.get("warnings") or []),
        metadata={"study_instance_uid": study_uid},
    )
    if case.verification.status == VerificationStatus.PASSED:
        evidence.mark_valid(verification_id)
    elif case.verification.status == VerificationStatus.REQUIRES_REVIEW:
        evidence.mark_requires_review(verification_id)
    else:
        evidence.invalidate(
            "Verification blocked this evidence.",
            verification_id=verification_id,
        )
    case.add_evidence(evidence)

    report_id = f"{case_id}-report-{uuid.uuid4().hex[:8]}"
    report = create_structured_draft_report(case, report_id=report_id)
    review = HumanReview(
        review_id=f"{case_id}-review-{uuid.uuid4().hex[:8]}",
        case_id=case_id,
        report_id=report.report_id,
        reviewed_evidence_ids=[evidence_id],
        reviewed_verification_ids=[verification_id],
    )
    case.add_human_review(review)

    # Save without committing: report and audit rows are added to the same
    # session below, then this function performs the only commit.
    CaseStatePersistence(db).save(case, commit=False)
    repo = MedicalCaseRepository(db)
    repo.add_report(
        report_id=report.report_id,
        case_id=case_id,
        status=report.status.value,
        report=report.to_dict(),
    )
    _audit(
        db,
        case_id,
        "analysis_completed",
        "evidence",
        evidence_id,
        {
            "tool": tool.name,
            "series_instance_uid": series_uid,
            "verification_status": case.verification.status.value,
            "report_id": report.report_id,
            "review_id": review.review_id,
        },
    )
    _audit(
        db,
        case_id,
        "verification_recorded",
        "verification",
        verification_id,
        {
            "status": case.verification.status.value,
            "human_review_required": True,
        },
    )
    _audit(
        db,
        case_id,
        "report_created",
        "report",
        report.report_id,
        {"status": report.status.value},
    )
    db.commit()

    return {
        "case_id": case_id,
        "status": case.status.value,
        "tool": tool.name,
        "evidence_id": evidence_id,
        "evidence": [
            {
                "evidence_id": evidence.evidence_id,
                "evidence_type": evidence.evidence_type,
                "status": evidence.status.value,
                "confidence": evidence.confidence,
                "series_uid": evidence.series_uid,
                "supporting_slices": evidence.supporting_slices,
                "verification_ids": evidence.verification_ids,
            }
        ],
        "verification": {
            "verification_id": verification_id,
            "status": case.verification.status.value,
            "human_review_required": True,
            "checks": case.verification.checks,
            "warnings": case.verification.warnings,
            "failed_checks": case.verification.failed_checks,
        },
        "report": report.to_dict(),
        "review": review.to_dict(),
        "human_review_required": True,
        "detection_result": detection_result,
        "verification_result": verification["verification_result"],
    }


def analysis_summary(db: Session, case_id: str) -> dict[str, Any] | None:
    """Reload persisted analysis for the workstation after a page refresh."""

    repo = MedicalCaseRepository(db)
    evidence_rows = repo.list_evidence(case_id)
    if not evidence_rows:
        return None
    verifications = repo.list_verifications(case_id)
    verification = verifications[-1] if verifications else None
    findings = (verification.findings or {}) if verification else {}
    review = repo.latest_human_review(case_id)
    evidence = []
    detection_result = {}
    for row in evidence_rows:
        metadata = row.metadata_json or {}
        detection_result = metadata.get("output") or detection_result
        evidence.append(
            {
                "evidence_id": row.evidence_id,
                "evidence_type": row.source_type,
                "status": row.status,
                "confidence": metadata.get("confidence"),
                "series_uid": metadata.get("series_uid"),
                "supporting_slices": metadata.get("supporting_slices") or [],
                "verification_ids": metadata.get("verification_ids") or [],
            }
        )
    return {
        "case_id": case_id,
        "status": repo.get_case(case_id).status,
        "evidence": evidence,
        "verification": {
            "verification_id": verification.verification_id if verification else None,
            "status": verification.status if verification else "not_recorded",
            "human_review_required": True,
            "checks": findings.get("checks") or [],
            "warnings": findings.get("warnings") or [],
            "failed_checks": findings.get("failed_checks") or [],
        },
        "report": latest_report(db, case_id),
        "review": _review_dict(review) if review else None,
        "human_review_required": True,
        "detection_result": detection_result,
    }


def latest_report(db: Session, case_id: str) -> dict[str, Any] | None:
    row = MedicalCaseRepository(db).latest_report(case_id)
    return row.report_json if row else None


def _review_dict(row) -> dict[str, Any]:
    return {
        "review_id": row.review_id,
        "case_id": row.case_id,
        "report_id": row.report_id,
        "status": row.status,
        "decision": row.decision,
        "reviewer_id": row.reviewer_id,
        "reviewer_comments": row.reviewer_comments or [],
        "modified_observations": row.modified_observations or [],
        "reviewed_evidence_ids": row.evidence_ids or [],
        "reviewed_verification_ids": row.verification_ids or [],
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "intervention_reason": row.reason,
    }


def review_action(
    db: Session,
    *,
    case_id: str,
    action: str,
    reviewer_id: str | None = None,
    reason: str | None = None,
    comments: list[str] | None = None,
    modified_observations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Apply a human-review action using only persisted DB records.

    This deliberately does not need an in-process CaseState, so report
    review can continue after an API restart.
    """

    repo = MedicalCaseRepository(db)
    case = repo.get_case(case_id)
    if case is None:
        raise LookupError(f"Case not found: {case_id}")
    review = repo.latest_human_review(case_id)
    if review is None:
        raise LookupError("No human review exists for this case yet.")
    if review.status != "pending":
        raise ValueError("Review has already been completed and cannot be changed.")

    if action == "start":
        if review.started_at is None:
            review.started_at = datetime.now(UTC)
        audit_action = "human_review_started"
        actor_id = reviewer_id
    elif action in {"accept", "modify", "reject"}:
        if not reviewer_id or not reviewer_id.strip():
            raise ValueError("Reviewer ID is required.")
        if action in {"modify", "reject"} and (not reason or not reason.strip()):
            raise ValueError(f"A reason is required when choosing '{action}'.")
        review.reviewer_id = reviewer_id.strip()
        review.decision = action
        review.status = "completed"
        review.reason = reason.strip() if reason else None
        review.reviewer_comments = comments or []
        review.modified_observations = modified_observations or []
        review.completed_at = datetime.now(UTC)
        if review.started_at is None:
            review.started_at = review.completed_at
        case.status = "completed"
        audit_action = "human_review_completed"
        actor_id = review.reviewer_id
    else:  # pragma: no cover - route validates action
        raise ValueError(f"Unknown review action: {action}")

    _audit(
        db,
        case_id,
        audit_action,
        "human_review",
        review.review_id,
        {
            "decision": review.decision,
            "status": review.status,
            "reason": review.reason,
            "report_id": review.report_id,
        },
        actor_type="human",
        actor_id=actor_id,
    )
    db.commit()
    db.refresh(review)
    return _review_dict(review)


def audit_trail(db: Session, case_id: str) -> list[dict[str, Any]]:
    events = MedicalCaseRepository(db).list_audit_events(case_id)
    return [
        {
            "event_id": event.event_id,
            "case_id": event.case_id,
            "actor_type": event.actor_type,
            "actor_id": event.actor_id,
            "action": event.action,
            "entity_type": event.entity_type,
            "entity_id": event.entity_id,
            "metadata": event.metadata_json or {},
            "timestamp": event.timestamp.isoformat() if event.timestamp else None,
        }
        for event in events
    ]


class StubICHTool(MedicalAITool):
    """Explicit demo/test tool. Never presented as a real model."""

    name = "ich_detection"
    description = "Deterministic Lean v1 demo stub; no model weights."
    MODEL_VERSION = "demo-stub"

    def run(self, input_data: dict[str, Any]) -> dict[str, Any]:
        volume = input_data["volume"]
        return {
            "tool": self.name,
            "status": "completed",
            "prediction": {
                "label": "hemorrhage_detected",
                "hemorrhage_detected": True,
                "any_probability": 0.91,
                "subtypes": {
                    "epidural": 0.01,
                    "intraparenchymal": 0.02,
                    "intraventricular": 0.01,
                    "subarachnoid": 0.03,
                    "subdural": 0.84,
                },
            },
            "series": {
                "slice_count": int(volume.shape[0]),
                "supporting_slices": [
                    {"slice_index": 0, "probability": 0.88},
                    {"slice_index": 1, "probability": 0.91},
                ],
            },
            "evidence": {
                "model": "demo-stub",
                "model_version": self.MODEL_VERSION,
            },
            "warnings": [
                "Demo stub output only; not a model prediction or diagnosis.",
                "Human review is required.",
            ],
        }
