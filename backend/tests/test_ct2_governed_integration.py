"""CT-2 governed integration using synthetic DICOM and fake detections.

The complete CaseState, safety-contract, task-graph, evidence and verifier
path runs in CI. Fake detections prove workflow governance only; they do
not prove lung-nodule detection accuracy. A genuine real-weight/real-series
test remains explicitly skipped until those private assets are supplied.
"""

from pathlib import Path

import pytest

from agent.case_state import (
    CaseModality,
    CaseState,
    CaseStatus,
    EvidenceItem,
    EvidenceProvenance,
    EvidenceStatus,
    VerificationStatus,
)
from agent.safety_contract import (
    DataPolicy,
    EscalationPolicy,
    OperationPolicy,
    ResourcePolicy,
    SafetyContract,
    UncertaintyPolicy,
)
from agent.task_graph import TaskNode, TaskStatus
from preprocessing.chest_ct_preprocessing import preprocess_chest_ct_series
from tests.synthetic_ct import build_fake_lung_tool, write_synthetic_chest_ct
from tools.lung_nodule_detection import LungNoduleDetectionTool
from verification.ct2_verification import CT2VerificationEngine


REAL_CASE_DIR = Path("uploads/CASE-LUNG-0001/series")
REAL_WEIGHTS = Path("models/monai/lung_nodule_ct_detection/models/model.pt")


def test_ct2_governed_integration(tmp_path):
    series = write_synthetic_chest_ct(tmp_path / "series")
    preprocessing = preprocess_chest_ct_series(series)
    datasets = preprocessing["datasets"]
    volume = preprocessing["volume"]
    voxel_spacing = tuple(map(float, preprocessing["voxel_spacing"]))

    assert len(datasets) == 8
    assert volume.shape == (8, 32, 32)
    assert volume.size > 0
    assert all(value > 0 for value in voxel_spacing)

    case = CaseState(
        case_id="CASE-SYNTHETIC-CT2",
        modality=CaseModality.CT,
        body_region="CHEST",
        clinical_question="Synthetic governed lung workflow evaluation.",
    )
    first = datasets[0]
    study_uid = str(first.StudyInstanceUID)
    series_uid = str(first.SeriesInstanceUID)
    for key, value in {
        "modality": "CT",
        "body_region": "CHEST",
        "study_instance_uid": study_uid,
        "series_instance_uid": series_uid,
        "slice_count": len(datasets),
        "voxel_spacing": voxel_spacing,
    }.items():
        case.update_metadata(key, value)

    contract = SafetyContract(
        contract_id="CT2-SYNTHETIC-DEMO",
        approved_tools=["lung_nodule_detection"],
        task_preconditions=[
            "CT modality required",
            "Chest body region required",
            "Valid 3D CT volume required",
        ],
        data_policy=DataPolicy(
            allowed_modalities=["CT"],
            allowed_body_regions=["CHEST"],
            required_data=["image", "acquisition_metadata"],
        ),
        operation_policy=OperationPolicy(
            allowed_operations=["observe", "detect", "recommend_review"],
            maximum_action_tier="T1",
        ),
        uncertainty_policy=UncertaintyPolicy(
            minimum_confidence=0.5,
            require_verification=True,
            abstain_on_missing_evidence=True,
            abstain_on_verification_failure=True,
        ),
        escalation_policy=EscalationPolicy(
            escalation_paths=["human_clinical_review"],
            human_review_required=True,
        ),
        resource_policy=ResourcePolicy(
            maximum_retries=0,
            timeout_seconds=300,
            maximum_concurrent_tools=1,
        ),
    )
    case.safety_contract = contract
    assert contract.is_tool_permitted("lung_nodule_detection")

    case.add_task(
        TaskNode(
            task_id="ct2-intake",
            task_type="intake",
            description="Validate synthetic chest CT input and metadata.",
            status=TaskStatus.PROPOSED,
            permitted_tools=[],
            preconditions=["CT modality", "Chest body region"],
            verification_required=False,
        )
    )
    case.task_graph.mark_completed("ct2-intake")
    case.add_task(
        TaskNode(
            task_id="ct2-lung-nodule-detection",
            task_type="lung_nodule_detection",
            description="Run synthetic governed lung-nodule workflow.",
            status=TaskStatus.PROPOSED,
            dependencies=["ct2-intake"],
            permitted_tools=["lung_nodule_detection"],
            preconditions=["Valid CT volume", "Valid chest metadata"],
            verification_required=True,
        )
    )
    assert any(
        task.task_id == "ct2-lung-nodule-detection"
        for task in case.task_graph.get_ready_tasks()
    )

    case.set_available_tools(["lung_nodule_detection"])
    case.select_tool("lung_nodule_detection")
    assert "lung_nodule_detection" in case.selected_tools

    start, end = 2, 6
    cropped = volume[start:end]
    crop_dataset = datasets[start]
    case.task_graph.get_task("ct2-lung-nodule-detection").status = (
        TaskStatus.RUNNING
    )
    result = build_fake_lung_tool().run(
        {
            "volume": cropped,
            "voxel_spacing": voxel_spacing,
            "image_position_patient": tuple(
                map(float, crop_dataset.ImagePositionPatient)
            ),
            "image_orientation_patient": tuple(
                map(float, crop_dataset.ImageOrientationPatient)
            ),
        }
    )
    assert result["tool_name"] == "lung_nodule_detection"
    assert result["prediction"][0]["box"].shape == (2, 6)

    case.task_graph.mark_completed("ct2-lung-nodule-detection")
    assert (
        case.task_graph.get_task("ct2-lung-nodule-detection").status
        == TaskStatus.COMPLETED
    )

    evidence = EvidenceItem(
        evidence_id="EV-CT2-SYNTHETIC",
        case_id=case.case_id,
        evidence_type="lung_nodule_detection",
        source="lung_nodule_detection",
        claim="Synthetic research/demo detection output for workflow testing.",
        output=result,
        status=EvidenceStatus.PROPOSED,
        confidence=None,
        applicable=True,
        image_ids=[],
        series_uid=series_uid,
        supporting_slices=[],
        supporting_regions=[],
        provenance=EvidenceProvenance(
            tool_name=result["tool_name"],
            tool_version=result["tool_version"],
            model_name=result["model_name"],
            model_version=result["model_version"],
            runtime=result["device"],
            input_references=[case.case_id, series_uid],
            metadata={
                "input_shape": result["input_shape"],
                "input_spacing": result["input_spacing"],
                "target_spacing": result["target_spacing"],
                "synthetic_fixture": True,
            },
        ),
        verification_ids=[],
        task_id="ct2-lung-nodule-detection",
        dependencies=[],
        warnings=result["warnings"],
        metadata={
            "clinical_use": result["clinical_use"],
            "verification_required": result["verification_required"],
        },
    )
    case.add_evidence(evidence)
    assert case.get_evidence("EV-CT2-SYNTHETIC") is evidence

    verification = CT2VerificationEngine().verify(
        {
            "ct_metadata": {
                "modality": "CT",
                "body_region": "CHEST",
                "slice_count": len(datasets),
                "voxel_spacing": voxel_spacing,
                "study_instance_uid": study_uid,
                "series_instance_uid": series_uid,
            },
            "detection_result": result,
        }
    )
    assert verification["decision"] == "verified_for_workflow_review"
    assert verification["human_review_required"] is True
    assert verification["failed_checks"] == []
    assert all(check["passed"] for check in verification["checks"])

    evidence.verification_ids.append("VER-CT2-SYNTHETIC")
    evidence.mark_requires_review()
    case.set_verification(
        status=VerificationStatus.REQUIRES_REVIEW,
        checks=verification["checks"],
        warnings=verification["warnings"],
        failed_checks=verification["failed_checks"],
        human_review_required=True,
    )
    case.set_status(CaseStatus.REQUIRES_REVIEW)

    assert evidence.status == EvidenceStatus.REQUIRES_REVIEW
    assert case.verification.human_review_required is True
    assert case.status == CaseStatus.REQUIRES_REVIEW
    assert case.verification.status == VerificationStatus.REQUIRES_REVIEW
    assert verification["safety"] == {
        "clinical_diagnosis_authorized": False,
        "treatment_authorized": False,
        "irreversible_action_authorized": False,
    }
    assert "EV-CT2-SYNTHETIC" not in {
        item.evidence_id for item in case.get_valid_evidence()
    }
    assert "EV-CT2-SYNTHETIC" in {
        item.evidence_id for item in case.get_review_required_evidence()
    }


@pytest.mark.skipif(
    not (REAL_WEIGHTS.exists() and REAL_CASE_DIR.exists()),
    reason="genuine CT-2 integration requires private lung model.pt and CASE-LUNG-0001 series",
)
def test_real_ct2_tool_when_assets_supplied():
    preprocessing = preprocess_chest_ct_series(REAL_CASE_DIR)
    dataset = preprocessing["datasets"][0]
    result = LungNoduleDetectionTool().run(
        {
            "volume": preprocessing["volume"],
            "voxel_spacing": preprocessing["voxel_spacing"],
            "image_position_patient": tuple(
                map(float, dataset.ImagePositionPatient)
            ),
            "image_orientation_patient": tuple(
                map(float, dataset.ImageOrientationPatient)
            ),
        }
    )
    assert result["tool_name"] == "lung_nodule_detection"
    assert isinstance(result["prediction"], list)
