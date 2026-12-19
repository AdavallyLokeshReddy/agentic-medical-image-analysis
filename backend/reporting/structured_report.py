from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from agent.case_state import (
    CaseState,
    EvidenceItem,
    EvidenceStatus,
)


class ReportStatus(str, Enum):
    DRAFT = "draft"
    REQUIRES_REVIEW = "requires_review"
    BLOCKED = "blocked"


@dataclass
class ReportObservation:
    evidence_id: str
    claim: str
    confidence: Optional[float] = None
    supporting_slices: list[int] = field(default_factory=list)
    verification_ids: list[str] = field(default_factory=list)
    # "verified" only for VALID evidence; review-required evidence is
    # surfaced explicitly as unverified, never as a verified finding.
    verification_status: str = "verified"
    unverified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "claim": self.claim,
            "confidence": self.confidence,
            "supporting_slices": self.supporting_slices,
            "verification_ids": self.verification_ids,
            "verification_status": self.verification_status,
            "unverified": self.unverified,
        }


def _unverified_claim(evidence: EvidenceItem) -> str:
    """Clearly-labelled claim for review-required evidence.

    Includes probability/subtype detail when the tool output carries it,
    plus any demo-stub warning, while keeping the safety boundary explicit:
    this is not a verified finding and not a diagnosis.
    """
    parts = [
        "UNVERIFIED — requires human review "
        "(not a verified finding or diagnosis):"
    ]
    if evidence.claim:
        parts.append(evidence.claim)

    output = evidence.output if isinstance(evidence.output, dict) else {}
    prediction = output.get("prediction") or {}
    if isinstance(prediction, dict):
        any_probability = prediction.get("any_probability")
        if any_probability is not None:
            parts.append(
                f"Any-haemorrhage probability: {float(any_probability):.3f}."
            )
        subtypes = (
            prediction.get("subtype_probabilities")
            or prediction.get("subtypes")
            or {}
        )
        if isinstance(subtypes, dict) and subtypes:
            detail = ", ".join(
                f"{name} {float(value):.3f}"
                for name, value in sorted(
                    subtypes.items(), key=lambda item: -float(item[1])
                )
            )
            parts.append(f"Subtype probabilities: {detail}.")

    warnings = list(evidence.warnings or []) + list(
        output.get("warnings") or []
    )
    model = str((output.get("evidence") or {}).get("model") or "")
    if "stub" in model.lower() and not any(
        "stub" in warning.lower() for warning in warnings
    ):
        warnings.append(
            "Demo stub output only; not a model prediction or diagnosis."
        )
    for warning in warnings:
        if warning not in parts:
            parts.append(warning)

    parts.append(
        f"Evidence {evidence.evidence_id}; verification status: "
        "requires_review. Human review is required before this can "
        "support a report finding."
    )
    return " ".join(parts)


@dataclass
class StructuredDraftReport:
    report_id: str
    case_id: str
    generated_at: str

    status: ReportStatus

    clinical_question: str
    modality: str
    body_region: str

    observations: list[ReportObservation] = field(default_factory=list)

    uncertainty: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    evidence_references: list[str] = field(default_factory=list)
    verification_status: str = "not_verified"

    human_review_required: bool = True
    triage: list[dict[str, Any]] = field(default_factory=list)

    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_id": self.report_id,
            "case_id": self.case_id,
            "generated_at": self.generated_at,
            "status": self.status.value,
            "clinical_question": self.clinical_question,
            "modality": self.modality,
            "body_region": self.body_region,
            "observations": [
                observation.to_dict()
                for observation in self.observations
            ],
            "uncertainty": self.uncertainty,
            "limitations": self.limitations,
            "evidence_references": self.evidence_references,
            "verification_status": self.verification_status,
            "human_review_required": self.human_review_required,
            "triage": self.triage,
            "provenance": self.provenance,
        }


def create_structured_draft_report(
    case: CaseState,
    report_id: str,
) -> StructuredDraftReport:
    """
    Create a governed structured draft report from CaseState.

    VALID evidence becomes verified report observations.
    Evidence requiring review is surfaced as clearly-labelled
    UNVERIFIED observations plus uncertainty — visible to the human
    reviewer, but never presented as a verified finding.
    INVALID evidence is excluded from observations.
    """

    valid_evidence = case.get_valid_evidence()
    review_evidence = case.get_review_required_evidence()

    observations: list[ReportObservation] = []
    evidence_references: list[str] = []
    uncertainty: list[str] = []
    limitations: list[str] = []

    # ---------------------------------------------------------
    # VALID evidence
    # ---------------------------------------------------------
    for evidence in valid_evidence:
        observations.append(
            ReportObservation(
                evidence_id=evidence.evidence_id,
                claim=evidence.claim,
                confidence=evidence.confidence,
                supporting_slices=evidence.supporting_slices,
                verification_ids=evidence.verification_ids,
            )
        )

        evidence_references.append(evidence.evidence_id)

    # ---------------------------------------------------------
    # Evidence requiring human review
    # ---------------------------------------------------------
    for evidence in review_evidence:
        observations.append(
            ReportObservation(
                evidence_id=evidence.evidence_id,
                claim=_unverified_claim(evidence),
                confidence=evidence.confidence,
                supporting_slices=evidence.supporting_slices,
                verification_ids=evidence.verification_ids,
                verification_status="requires_review",
                unverified=True,
            )
        )
        uncertainty.append(
            f"Evidence {evidence.evidence_id} requires review "
            f"before it can support a report finding."
        )

        evidence_references.append(evidence.evidence_id)

    # ---------------------------------------------------------
    # Case-level warnings and limitations
    # ---------------------------------------------------------
    limitations.extend(case.warnings)

    # ---------------------------------------------------------
    # Determine report status
    # ---------------------------------------------------------
    if not valid_evidence and not review_evidence:
        status = ReportStatus.BLOCKED
        verification_status = "no_eligible_evidence"
    elif review_evidence:
        status = ReportStatus.REQUIRES_REVIEW
        verification_status = "review_required"
    else:
        status = ReportStatus.DRAFT
        verification_status = "verified_evidence_available"

    return StructuredDraftReport(
        report_id=report_id,
        case_id=case.case_id,
        generated_at=datetime.now(timezone.utc).isoformat(),

        status=status,

        clinical_question=case.clinical_question,
        modality=case.modality.value,
        body_region=case.body_region,

        observations=observations,

        uncertainty=uncertainty,
        limitations=limitations,

        evidence_references=evidence_references,
        verification_status=verification_status,

        # The report is always subject to human clinical review.
        human_review_required=True,
        triage=[
            {
                **record.to_dict(),
                "verification_status": getattr(
                    record.verification_status,
                    "value",
                    record.verification_status,
                ),
                "approval_state": (
                    "approved"
                    if record.approved_by
                    else "pending_human_approval"
                ),
            }
            for record in case.triage_records
        ],

        provenance={
            "generator": "governed_medical_imaging_agent",
            "case_id": case.case_id,
            "evidence_ids": evidence_references,
        },
    )