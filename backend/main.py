import io
import logging
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Annotated, Optional

import numpy as np
import pydicom
from fastapi import Body, Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.audit import AuditService
from database.connection import get_db, init_db
from database.repository import MedicalCaseRepository
from preprocessing.ct_preprocessing import preprocess_ct_series
from storage import DicomStorage
from workflow_service import (
    StubICHTool,
    analysis_summary,
    analyze_case,
    audit_trail,
    latest_report,
    review_action,
)


# ============================================================
# APP CONFIGURATION
# ============================================================

logger = logging.getLogger(__name__)

from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_app):
    if os.getenv("INIT_DB", "0") == "1":
        init_db()
    yield


app = FastAPI(
    title="Agentic Medical AI Backend",
    description="Lean v1 governed CT workflow research prototype",
    version="1.0.0",
    lifespan=lifespan,
)

FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"
app.mount("/app", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")


# ============================================================
# DIRECTORIES
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
_storage_client_override = None


def get_storage() -> DicomStorage:
    """Storage boundary: private Backblaze B2/S3 when configured, local disk otherwise."""
    return DicomStorage(UPLOAD_DIR, client=_storage_client_override)


def _positive_int_env(name: str, default: int) -> int:
    """Read a positive integer limit, falling back safely on bad config."""

    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        return default
    return value if value > 0 else default


def upload_limits() -> tuple[int, int, int]:
    """Return (max files, max bytes/file, max total bytes) for one upload."""

    return (
        _positive_int_env("MAX_UPLOAD_FILES", 512),
        _positive_int_env("MAX_UPLOAD_FILE_BYTES", 32 * 1024 * 1024),
        _positive_int_env("MAX_UPLOAD_TOTAL_BYTES", 512 * 1024 * 1024),
    )


def max_cases() -> int:
    """Total case cap (MAX_CASES); 0/unset means unlimited (local dev).

    The public demo sets MAX_CASES in render.yaml so anonymous visitors
    cannot exhaust the free database/object-storage tiers.
    """

    try:
        value = int(os.getenv("MAX_CASES", "0"))
    except ValueError:
        return 0
    return value if value > 0 else 0


def demo_mode() -> bool:
    return os.getenv("DEMO_STUB_ICH", "0") == "1"


# ============================================================
# CASE DEFAULTS
# ============================================================
#
# Cases are stored in PostgreSQL (see database/). DICOM files stay
# in private Backblaze B2/S3 object storage when configured, else under UPLOAD_DIR. The API currently supports one workflow:
# non-contrast head CT, so new cases start with these defaults.

DEFAULT_MODALITY = "CT"
DEFAULT_BODY_REGION = "head"
DEFAULT_CLINICAL_QUESTION = (
    "Non-contrast head CT review (research prototype)"
)


# ============================================================
# PYDANTIC MODELS
# ============================================================

class CaseCreateRequest(BaseModel):
    """Optional human label for finding the case in history later.

    Research/demo label only — never a patient name or identifier.
    """

    name: Optional[str] = Field(default=None, max_length=120)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value):
        if value is None:
            return None
        cleaned = " ".join(str(value).split())
        return cleaned or None


class CaseCreateResponse(BaseModel):
    case_id: str
    status: str
    name: Optional[str] = None


class AnalyzeRequest(BaseModel):
    series_uid: Optional[str] = None


class ReviewRequest(BaseModel):
    reviewer_id: Optional[str] = Field(default=None, max_length=80)
    reason: Optional[str] = Field(default=None, max_length=500)
    comments: list[Annotated[str, Field(max_length=1000)]] = Field(
        default_factory=list, max_length=20
    )
    modified_observations: list[dict] = Field(
        default_factory=list, max_length=50
    )


def get_ich_tool():
    """Load the real ICH wrapper lazily; tests override this dependency."""

    if os.getenv("DEMO_STUB_ICH", "0") == "1":
        return StubICHTool()
    try:
        from tools.ich_detection import ICHDetectionTool

        return ICHDetectionTool()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "ICH model runtime is unavailable in this environment. "
                "Install the external skp code and model weights, or "
                "inject a compatible tool for testing."
            ),
        ) from exc


# ============================================================
# HELPER FUNCTIONS
# ============================================================

def validate_case_id(case_id: str):
    """
    Prevent unsafe path values.

    Expected examples:
        CASE-0001
        CASE-0002
        CASE-0003
    """

    if not re.fullmatch(r"[A-Za-z0-9_-]+", case_id):
        raise HTTPException(
            status_code=400,
            detail="Invalid case_id. Use only letters, numbers, '-' and '_'."
        )


def get_case_dir(case_id: str) -> Path:
    """
    Return the directory belonging to a case.
    """

    validate_case_id(case_id)

    case_dir = UPLOAD_DIR / case_id
    case_dir.mkdir(parents=True, exist_ok=True)

    return case_dir


def validate_dicom_file(file_path: Path):
    """
    Validate one DICOM file for CT processing.
    """

    try:
        ds = pydicom.dcmread(str(file_path))
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Could not read DICOM file: {file_path.name}"
        ) from exc

    modality = str(getattr(ds, "Modality", "")).upper()

    if modality != "CT":
        raise HTTPException(
            status_code=400,
            detail=(
                f"{file_path.name} is not a CT image. "
                f"Found modality: {modality}"
            )
        )

    if not hasattr(ds, "PixelData"):
        raise HTTPException(
            status_code=400,
            detail=f"{file_path.name} does not contain pixel data."
        )

    study_uid = str(
        getattr(ds, "StudyInstanceUID", "")
    )

    series_uid = str(
        getattr(ds, "SeriesInstanceUID", "")
    )

    if not study_uid:
        raise HTTPException(
            status_code=400,
            detail=f"{file_path.name} is missing StudyInstanceUID."
        )

    if not series_uid:
        raise HTTPException(
            status_code=400,
            detail=f"{file_path.name} is missing SeriesInstanceUID."
        )

    return ds


# DICOM fields that can identify a patient or encounter. In public-demo
# mode (DEMO_STUB_ICH=1) these are stripped/replaced BEFORE storage, so
# real CT series can be tried without the original identifiers ever
# reaching object storage or the database. This is basic header
# de-identification, not a compliance proof: burned-in pixel text is
# not inspected/removed, and Study/Series UIDs are retained so slices
# stay grouped as one series for the workflow.
DEIDENTIFY_REPLACEMENTS = {
    "PatientName": "ANONYMOUS^DEMO",
    "PatientID": "ANONYMOUS-DEMO",
    "PatientBirthDate": "",
    "PatientSex": "",
    "PatientAge": "",
    "OtherPatientIDs": "",
    "OtherPatientNames": "",
    "PatientAddress": "",
    "PatientTelephoneNumbers": "",
    "ReferringPhysicianName": "",
    "ReferringPhysicianAddress": "",
    "ReferringPhysicianTelephoneNumbers": "",
    "AccessionNumber": "",
    "InstitutionName": "",
    "InstitutionAddress": "",
    "InstitutionalDepartmentName": "",
    "PhysiciansOfRecord": "",
    "PerformingPhysicianName": "",
    "OperatorsName": "",
    "StudyID": "",
    "StudyDescription": "De-identified demo CT",
    "SeriesDescription": "De-identified demo CT series",
    "ProtocolName": "",
    "StationName": "",
    "DeviceSerialNumber": "",
    "RequestingPhysician": "",
    "NameOfPhysiciansReadingStudy": "",
    "PatientComments": "",
    "AdditionalPatientHistory": "",
    "EthnicGroup": "",
    "Occupation": "",
    "CountryOfResidence": "",
    "RegionOfResidence": "",
    "CurrentPatientLocation": "",
}


def deidentify_dataset(ds) -> list[str]:
    """Strip patient/encounter identifiers in-place; return changed fields.

    Original values are never returned, logged, or stored.
    """
    changed = []
    for field, replacement in DEIDENTIFY_REPLACEMENTS.items():
        value = str(getattr(ds, field, "") or "").strip()
        if value and value != replacement:
            setattr(ds, field, replacement)
            changed.append(field)
        elif value == replacement:
            pass
    # Private tags can carry vendor identifiers; drop them in demo mode.
    try:
        ds.remove_private_tags()
    except Exception:
        pass
    ds.PatientIdentityRemoved = "YES"
    ds.DeidentificationMethod = "Header identifiers stripped on demo upload"
    return changed


from contextlib import contextmanager as _contextmanager


@_contextmanager
def selected_series(case_id: str, series_uid: Optional[str] = None):
    """Yield (series_uid, local DICOM paths), downloading from B2 if needed.

    Remote files live only in a temporary directory for the duration of
    the request and are removed when the context exits.
    """
    validate_case_id(case_id)
    if series_uid and not re.fullmatch(r"[0-9.]+", series_uid):
        raise HTTPException(status_code=400, detail="Invalid SeriesInstanceUID.")
    try:
        with get_storage().materialize(case_id, series_uid) as selected:
            yield selected
    except FileNotFoundError as exc:
        detail = (
            f"No DICOM files found in series: {series_uid}"
            if series_uid else "No DICOM series found for this case."
        )
        raise HTTPException(status_code=404, detail=detail) from exc

def get_next_case_id(repository: MedicalCaseRepository) -> str:
    """
    Generate the next case ID.

    Example:
        CASE-0001
        CASE-0002
        CASE-0003

    The number continues after the highest ID found in PostgreSQL
    or among the case folders on disk, so a stale folder is never
    reused for a new case.
    """

    existing_numbers = []

    for case_id in repository.list_case_ids():

        match = re.fullmatch(
            r"CASE-(\d+)",
            case_id
        )

        if match:
            existing_numbers.append(
                int(match.group(1))
            )

    for existing_case_id in get_storage().list_case_ids():

        match = re.fullmatch(
            r"CASE-(\d+)",
            existing_case_id
        )

        if match:
            existing_numbers.append(
                int(match.group(1))
            )

    if not existing_numbers:
        next_number = 1
    else:
        next_number = max(existing_numbers) + 1

    return f"CASE-{next_number:04d}"


def require_case(
    case_id: str,
    repository: MedicalCaseRepository
):
    """
    Return the stored case, or raise 404 when it does not exist.
    """

    validate_case_id(case_id)

    case = repository.get_case(case_id)

    if case is None:
        raise HTTPException(
            status_code=404,
            detail=f"Case not found: {case_id}"
        )

    return case


def case_file_summary(case_id: str):
    """Return (selected_series_uid, files_uploaded) from DICOM storage."""
    validate_case_id(case_id)
    return get_storage().summary(case_id)


# ============================================================
# ROOT ENDPOINT
# ============================================================

@app.get("/")
def root():
    return {
        "application": "Agentic Medical AI Backend",
        "version": "1.0.0",
        "status": "running",
        "ui": "/app/",
        "docs": "/docs",
    }


@app.get("/ui", include_in_schema=False)
def ui_redirect():
    return RedirectResponse(url="/app/")


# ============================================================
# CREATE CASE
# ============================================================

@app.post(
    "/cases",
    response_model=CaseCreateResponse
)
def create_case(payload: CaseCreateRequest | None = Body(default=None), db: Session = Depends(get_db)):
    case_name = payload.name if payload else None

    repository = MedicalCaseRepository(db)
    audit = AuditService(db)

    cap = max_cases()
    if cap:
        _rows, total = repository.list_cases(limit=1)
        if total >= cap:
            raise HTTPException(
                status_code=429,
                detail=(
                    "Demo case limit reached. Existing cases remain "
                    "available in history; new cases are paused to "
                    "protect the free-tier demo."
                ),
            )

    # Two requests can pick the same next ID at the same time.
    # The primary key rejects the second insert, so pick again.
    for _attempt in range(3):

        case_id = get_next_case_id(repository)

        try:

            repository.create_case(
                case_id=case_id,
                modality=DEFAULT_MODALITY,
                body_region=DEFAULT_BODY_REGION,
                clinical_question=DEFAULT_CLINICAL_QUESTION,
                status="created",
                name=case_name,
            )

            audit.record_event(
                event_id=f"{case_id}-created",
                case_id=case_id,
                actor_type="system",
                action="case_created",
                entity_type="case",
                entity_id=case_id,
                metadata={
                    "modality": DEFAULT_MODALITY,
                    "body_region": DEFAULT_BODY_REGION,
                    "clinical_question": (
                        DEFAULT_CLINICAL_QUESTION
                    ),
                    "has_name": bool(case_name),
                },
            )

            db.commit()

            break

        except IntegrityError:

            db.rollback()

    else:

        raise HTTPException(
            status_code=500,
            detail="Could not allocate a case ID. Please retry."
        )

    if not get_storage().remote:
        (get_case_dir(case_id) / "series").mkdir(parents=True, exist_ok=True)

    return {
        "case_id": case_id,
        "status": "created",
        "name": case_name,
    }


# ============================================================
# CASE HISTORY LIST / SEARCH
# ============================================================

def _case_summary(repository: MedicalCaseRepository, case) -> dict:
    """History summary only — no DICOM, report body, or clinical text."""
    _series_uid, files_uploaded = case_file_summary(case.case_id)
    triage = repository.latest_triage(case.case_id)
    review = repository.latest_human_review(case.case_id)
    report = repository.latest_report(case.case_id)
    return {
        "case_id": case.case_id,
        "name": case.name,
        "status": case.status,
        "modality": case.modality,
        "body_region": case.body_region,
        "created_at": case.created_at.isoformat() if case.created_at else None,
        "updated_at": case.updated_at.isoformat() if case.updated_at else None,
        "files_uploaded": files_uploaded,
        "triage": (
            {
                "level": triage.level,
                "approval_state": (
                    "approved" if triage.approved_by
                    else "pending_human_approval"
                ),
                "approved_by": triage.approved_by,
            }
            if triage else None
        ),
        "review": (
            {"status": review.status, "decision": review.decision}
            if review else None
        ),
        "report_available": report is not None,
    }


@app.get("/cases")
def list_cases(
    q: Optional[str] = Query(default=None, max_length=120),
    status: Optional[str] = Query(default=None, max_length=50),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    """Search case history by case ID, name, or status; newest first."""
    repository = MedicalCaseRepository(db)
    rows, total = repository.list_cases(
        query=q, status=status, limit=limit, offset=offset
    )
    return {
        "cases": [_case_summary(repository, case) for case in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }


# ============================================================
# GET CASE
# ============================================================

@app.get("/cases/{case_id}")
def get_case(
    case_id: str,
    db: Session = Depends(get_db)
):

    case = require_case(
        case_id,
        MedicalCaseRepository(db)
    )

    selected_series_uid, files_uploaded = (
        case_file_summary(case_id)
    )

    return {
        "case_id": case.case_id,
        "name": case.name,
        "status": case.status,
        "created_at": case.created_at.isoformat() if case.created_at else None,
        "updated_at": case.updated_at.isoformat() if case.updated_at else None,
        "selected_series_uid": selected_series_uid,
        "files_uploaded": files_uploaded
    }


# ============================================================
# MULTI-FILE DICOM UPLOAD
# ============================================================

@app.post("/cases/{case_id}/upload")
async def upload_dicom(
    case_id: str,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db)
):
    """
    Upload one or multiple DICOM files.

    v0.5.0 supports:

        files: list[UploadFile]

    Therefore Swagger will allow multiple DICOM files
    to be selected in one request.
    """

    repository = MedicalCaseRepository(db)

    require_case(
        case_id,
        repository
    )

    if not files:
        raise HTTPException(
            status_code=400,
            detail="No files were provided."
        )

    max_files, max_file_bytes, max_total_bytes = upload_limits()
    if len(files) > max_files:
        raise HTTPException(
            status_code=413,
            detail=f"Upload at most {max_files} DICOM files at a time.",
        )

    uploaded_files = []

    # --------------------------------------------------------
    # STEP 1: Save uploaded files temporarily
    # --------------------------------------------------------

    temp_dir = Path(tempfile.mkdtemp(prefix="dicom-upload-"))

    total_upload_bytes = 0

    try:

        for upload in files:

            if not upload.filename:
                raise HTTPException(
                    status_code=400,
                    detail="One uploaded file has no filename."
                )

            original_name = Path(
                upload.filename
            ).name

            if not original_name.lower().endswith(".dcm"):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{original_name} is not a DICOM file. "
                        "Only .dcm files are accepted."
                    )
                )

            temp_path = temp_dir / original_name
            counter = 1
            while temp_path.exists():
                temp_path = temp_dir / f"{Path(original_name).stem}_{counter}.dcm"
                counter += 1
            file_bytes = 0

            with temp_path.open("wb") as buffer:

                while True:

                    chunk = await upload.read(
                        1024 * 1024
                    )

                    if not chunk:
                        break

                    file_bytes += len(chunk)
                    total_upload_bytes += len(chunk)
                    if file_bytes > max_file_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail=(
                                f"{original_name} exceeds the "
                                f"{max_file_bytes}-byte per-file upload limit."
                            ),
                        )
                    if total_upload_bytes > max_total_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail=(
                                "Upload exceeds the "
                                f"{max_total_bytes}-byte total upload limit."
                            ),
                        )

                    buffer.write(chunk)

            uploaded_files.append(temp_path)

    except Exception:
        shutil.rmtree(
            temp_dir,
            ignore_errors=True
        )
        raise

    # --------------------------------------------------------
    # STEP 2: Validate every DICOM file
    # --------------------------------------------------------

    datasets = []
    deidentified_fields: set[str] = set()

    try:

        for temp_path in uploaded_files:

            ds = validate_dicom_file(
                temp_path
            )

            if demo_mode():
                deidentified_fields.update(deidentify_dataset(ds))
                # Rewrite the temp file so only the de-identified copy
                # can reach storage; original identifiers never persist.
                ds.save_as(str(temp_path), enforce_file_format=True)

            datasets.append(ds)

    except Exception:

        shutil.rmtree(
            temp_dir,
            ignore_errors=True
        )

        raise

    # --------------------------------------------------------
    # STEP 3: Make sure every file belongs to the same series
    # --------------------------------------------------------

    study_uids = {
        str(getattr(
            ds,
            "StudyInstanceUID",
            ""
        ))
        for ds in datasets
    }

    series_uids = {
        str(getattr(
            ds,
            "SeriesInstanceUID",
            ""
        ))
        for ds in datasets
    }

    modalities = {
        str(getattr(
            ds,
            "Modality",
            ""
        )).upper()
        for ds in datasets
    }

    if len(modalities) != 1 or "CT" not in modalities:

        shutil.rmtree(
            temp_dir,
            ignore_errors=True
        )

        raise HTTPException(
            status_code=400,
            detail="All uploaded files must be CT images."
        )

    if len(study_uids) != 1:

        shutil.rmtree(
            temp_dir,
            ignore_errors=True
        )

        raise HTTPException(
            status_code=400,
            detail=(
                "Uploaded files belong to different studies. "
                "Upload one CT series at a time."
            )
        )

    if len(series_uids) != 1:

        shutil.rmtree(
            temp_dir,
            ignore_errors=True
        )

        raise HTTPException(
            status_code=400,
            detail=(
                "Uploaded files belong to different series. "
                "Upload one CT series at a time."
            )
        )

    study_uid = next(iter(study_uids))
    series_uid = next(iter(series_uids))

    # --------------------------------------------------------
    # STEP 4/5: Save into private object storage (or local disk)
    # --------------------------------------------------------
    storage = get_storage()
    used_names = storage.existing_names(case_id, series_uid)
    to_save = []
    for temp_path in uploaded_files:
        name = temp_path.name
        stem, suffix = Path(name).stem, Path(name).suffix
        counter = 1
        while name in used_names:
            name = f"{stem}_{counter}{suffix}"
            counter += 1
        used_names.add(name)
        to_save.append((temp_path, name))
    try:
        saved_files = storage.save_files(case_id, series_uid, to_save)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail="Failed to save uploaded DICOM files.",
        ) from exc
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    # --------------------------------------------------------
    # STEP 6: Record the upload in PostgreSQL
    # --------------------------------------------------------
    #
    # The files are already in storage at this point. If the database
    # write fails, the request returns an error and the files stay
    # in storage, but the case status is not advanced.

    case = require_case(
        case_id,
        repository
    )

    case.status = "uploaded"

    AuditService(db).record_event(
        event_id=f"{case_id}-upload-{uuid.uuid4().hex[:12]}",
        case_id=case_id,
        actor_type="system",
        action="dicom_uploaded",
        entity_type="case",
        entity_id=case_id,
        metadata={
            "study_instance_uid": study_uid,
            "series_instance_uid": series_uid,
            "uploaded_count": len(saved_files),
            "files": saved_files,
            "deidentified": bool(deidentified_fields),
            "deidentified_fields": sorted(deidentified_fields),
        },
    )

    db.commit()

    all_series_files = get_storage().list_series(case_id).get(series_uid, [])

    return {
        "case_id": case_id,
        "status": "uploaded",
        "uploaded_count": len(saved_files),
        "series_file_count": len(all_series_files),
        "study_instance_uid": study_uid,
        "series_instance_uid": series_uid,
        "modality": "CT",
        "files": saved_files,
        "deidentified": bool(deidentified_fields),
        "deidentified_fields": sorted(deidentified_fields),
        "deidentification_note": (
            "Patient-identifying DICOM header fields were removed "
            "before storage." if deidentified_fields else None
        ),
    }


# ============================================================
# ANALYZE CASE (Lean v1 governed CT/ICH path)
# ============================================================

@app.post("/cases/{case_id}/analyze")
def analyze(
    case_id: str,
    request: AnalyzeRequest | None = None,
    db: Session = Depends(get_db),
    tool=Depends(get_ich_tool),
):
    """Synchronously analyze one uploaded CT series.

    One analysis per case: only ``uploaded`` cases may enter, and a
    successful run moves the case to ``requires_review``.
    """

    repository = MedicalCaseRepository(db)
    case = require_case(case_id, repository)
    if case.status != "uploaded":
        raise HTTPException(
            status_code=409,
            detail=(
                f"Case {case_id} is '{case.status}'; analysis requires "
                "an uploaded case and can run only once."
            ),
        )

    requested_uid = request.series_uid if request else None
    try:
        series_context = selected_series(case_id, requested_uid)
        selected_uid, dicom_files = series_context.__enter__()
    except HTTPException as exc:
        if exc.status_code == 404 and not requested_uid:
            raise HTTPException(status_code=409, detail="Case is uploaded but no DICOM series was found in storage.") from exc
        raise
    try:
        try:
            processed = preprocess_ct_series([str(path) for path in dicom_files])
            first = pydicom.dcmread(str(dicom_files[0]), stop_before_pixels=True)
        except Exception as exc:
            logger.exception("Could not preprocess CT series for %s", case_id)
            raise HTTPException(
                status_code=400,
                detail="Could not preprocess CT series. Check the uploaded DICOM series and retry.",
            ) from exc

        try:
            return analyze_case(
                db,
                case_id=case_id,
                clinical_question=case.clinical_question,
                tool=tool,
                volume=processed["volume"],
                voxel_spacing=processed["voxel_spacing"],
                study_uid=str(getattr(first, "StudyInstanceUID", "")),
                series_uid=selected_uid,
                slice_count=len(dicom_files),
            )
        except HTTPException:
            db.rollback()
            raise
        except Exception as exc:
            db.rollback()
            logger.exception("Analysis workflow failed for %s", case_id)
            raise HTTPException(
                status_code=500,
                detail="Analysis workflow failed. Please retry; the case remains uploaded.",
            ) from exc
    finally:
        series_context.__exit__(None, None, None)


# ============================================================
# REPORT, HUMAN REVIEW AND AUDIT
# ============================================================

@app.get("/cases/{case_id}/analysis")
def get_analysis(case_id: str, db: Session = Depends(get_db)):
    require_case(case_id, MedicalCaseRepository(db))
    summary = analysis_summary(db, case_id)
    if summary is None:
        raise HTTPException(
            status_code=404,
            detail="No analysis evidence exists for this case yet.",
        )
    return summary


@app.get("/cases/{case_id}/report")
def get_report(case_id: str, db: Session = Depends(get_db)):
    require_case(case_id, MedicalCaseRepository(db))
    report = latest_report(db, case_id)
    if report is None:
        raise HTTPException(
            status_code=404,
            detail="No structured report exists for this case yet.",
        )
    return report


@app.post("/cases/{case_id}/review/{action}")
def review(
    case_id: str,
    action: str,
    request: ReviewRequest | None = None,
    db: Session = Depends(get_db),
):
    validate_case_id(case_id)
    if action not in {"start", "accept", "modify", "reject"}:
        raise HTTPException(status_code=404, detail="Unknown review action.")
    request = request or ReviewRequest()
    try:
        return review_action(
            db,
            case_id=case_id,
            action=action,
            reviewer_id=request.reviewer_id,
            reason=request.reason,
            comments=request.comments,
            modified_observations=request.modified_observations,
        )
    except LookupError as exc:
        db.rollback()
        status = 404 if "Case not found" in str(exc) else 409
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/cases/{case_id}/audit")
def get_audit(case_id: str, db: Session = Depends(get_db)):
    require_case(case_id, MedicalCaseRepository(db))
    return {"case_id": case_id, "events": audit_trail(db, case_id)}


# ============================================================
# LIST SERIES
# ============================================================

@app.get("/cases/{case_id}/series")
def list_series(case_id: str):
    validate_case_id(case_id)
    storage = get_storage()
    all_series = storage.list_series(case_id)
    selected_series_uid, _ = storage.summary(case_id)
    series_list = []
    for uid, files in all_series.items():
        try:
            with storage.materialize(case_id, uid) as (_, paths):
                ds = pydicom.dcmread(str(paths[0]), stop_before_pixels=True)
        except Exception:
            continue
        series_list.append({
            "series_instance_uid": str(getattr(ds, "SeriesInstanceUID", uid)),
            "study_instance_uid": str(getattr(ds, "StudyInstanceUID", "")),
            "modality": str(getattr(ds, "Modality", "")).upper(),
            "series_description": str(getattr(ds, "SeriesDescription", "")),
            "slice_count": len(files),
            "selected": selected_series_uid == uid,
        })
    return {"case_id": case_id, "series_count": len(series_list), "series": series_list}


# ============================================================
# IMAGE INFO
# ============================================================

@app.get("/cases/{case_id}/image-info")
def image_info(
    case_id: str,
    series_uid: Optional[str] = None
):

    with selected_series(case_id, series_uid) as (selected_uid, dicom_files):

        try:

            ds = pydicom.dcmread(
                str(dicom_files[0])
            )

        except Exception as exc:

            raise HTTPException(
                status_code=400,
                detail="Could not read DICOM image."
            ) from exc

        try:

            pixel_array = ds.pixel_array

            min_value = int(
                np.min(pixel_array)
            )

            max_value = int(
                np.max(pixel_array)
            )

            data_type = str(
                pixel_array.dtype
            )

        except Exception as exc:

            raise HTTPException(
                status_code=400,
                detail="Could not read DICOM pixel data."
            ) from exc

        return {
            "case_id": case_id,
            "series_instance_uid": selected_uid,
            "modality": str(
                getattr(
                    ds,
                    "Modality",
                    ""
                )
            ).upper(),
            "rows": int(
                getattr(
                    ds,
                    "Rows",
                    0
                )
            ),
            "columns": int(
                getattr(
                    ds,
                    "Columns",
                    0
                )
            ),
            "slice_count": len(
                dicom_files
            ),
            "pixel_data_available": (
                hasattr(ds, "PixelData")
            ),
            "min_pixel_value": min_value,
            "max_pixel_value": max_value,
            "data_type": data_type
        }


# ============================================================
# CT DATA
# ============================================================

@app.get("/cases/{case_id}/ct-data")
def ct_data(
    case_id: str,
    series_uid: Optional[str] = None
):

    with selected_series(case_id, series_uid) as (selected_uid, dicom_files):

        try:

            processed = preprocess_ct_series(
                [
                    str(file_path)
                    for file_path in dicom_files
                ]
            )

        except ValueError as exc:

            raise HTTPException(
                status_code=400,
                detail=str(exc)
            ) from exc

        except Exception as exc:

            raise HTTPException(
                status_code=500,
                detail="Failed to preprocess CT series."
            ) from exc

        volume = processed["volume"]

        return {
            "case_id": case_id,
            "series_instance_uid": selected_uid,
            "modality": "CT",
            "volume_shape": list(
                volume.shape
            ),
            "hu_min": float(
                np.min(volume)
            ),
            "hu_max": float(
                np.max(volume)
            ),
            "hu_mean": float(
                np.mean(volume)
            )
        }


# ============================================================
# CT PREVIEW
# ============================================================

@app.get("/cases/{case_id}/preview")
def preview(
    case_id: str,
    series_uid: Optional[str] = None
):

    with selected_series(case_id, series_uid) as (selected_uid, dicom_files):

        try:

            processed = preprocess_ct_series(
                [
                    str(file_path)
                    for file_path in dicom_files
                ]
            )

        except ValueError as exc:

            raise HTTPException(
                status_code=400,
                detail=str(exc)
            ) from exc

        except Exception as exc:

            raise HTTPException(
                status_code=500,
                detail="Failed to preprocess CT series."
            ) from exc

        volume = processed["volume"]

        if volume.ndim != 3:

            raise HTTPException(
                status_code=500,
                detail="Expected a 3D CT volume."
            )

        # --------------------------------------------------------
        # Select middle slice
        # --------------------------------------------------------

        middle_index = volume.shape[0] // 2

        middle_slice = volume[
            middle_index
        ]

        # --------------------------------------------------------
        # Brain-style window
        #
        # Center = 40 HU
        # Width  = 80 HU
        # --------------------------------------------------------

        window_center = 40
        window_width = 80

        lower = (
            window_center
            - window_width / 2
        )

        upper = (
            window_center
            + window_width / 2
        )

        windowed = np.clip(
            middle_slice,
            lower,
            upper
        )

        normalized = (
            (
                windowed - lower
            )
            /
            (
                upper - lower
            )
            *
            255
        ).astype(np.uint8)

        # --------------------------------------------------------
        # Convert NumPy image to PNG
        # --------------------------------------------------------

        try:

            from PIL import Image

            image = Image.fromarray(
                normalized
            )

            image_buffer = io.BytesIO()

            image.save(
                image_buffer,
                format="PNG"
            )

            image_buffer.seek(0)

        except Exception as exc:

            raise HTTPException(
                status_code=500,
                detail="Failed to generate CT preview."
            ) from exc

        return StreamingResponse(
            image_buffer,
            media_type="image/png",
            headers={
                "X-Case-ID": case_id,
                "X-Series-Instance-UID": selected_uid,
                "X-Slice-Index": str(
                    middle_index
                ),
                "X-Slice-Count": str(
                    volume.shape[0]
                )
            }
        )


# ============================================================
# SERIES INFORMATION
# ============================================================

@app.get("/cases/{case_id}/series-info")
def series_info(
    case_id: str,
    series_uid: Optional[str] = None
):

    with selected_series(case_id, series_uid) as (selected_uid, dicom_files):

        # --------------------------------------------------------
        # Read first DICOM for metadata
        # --------------------------------------------------------

        try:

            first_ds = pydicom.dcmread(
                str(dicom_files[0]),
                stop_before_pixels=True
            )

        except Exception as exc:

            raise HTTPException(
                status_code=400,
                detail="Could not read series metadata."
            ) from exc

        modality = str(
            getattr(
                first_ds,
                "Modality",
                ""
            )
        ).upper()

        study_uid = str(
            getattr(
                first_ds,
                "StudyInstanceUID",
                ""
            )
        )

        actual_series_uid = str(
            getattr(
                first_ds,
                "SeriesInstanceUID",
                ""
            )
        )

        # --------------------------------------------------------
        # Only CT is currently supported by preprocessing
        # --------------------------------------------------------

        if modality != "CT":

            return {
                "case_id": case_id,
                "modality": modality,
                "study_instance_uid": study_uid,
                "series_instance_uid": actual_series_uid,
                "slice_count": len(dicom_files),
                "series_status": "unsupported_modality"
            }

        # --------------------------------------------------------
        # Validate and build CT volume
        # --------------------------------------------------------

        try:

            processed = preprocess_ct_series(
                [
                    str(file_path)
                    for file_path in dicom_files
                ]
            )

        except ValueError as exc:

            return {
                "case_id": case_id,
                "modality": modality,
                "study_instance_uid": study_uid,
                "series_instance_uid": actual_series_uid,
                "slice_count": len(dicom_files),
                "series_status": "invalid",
                "validation_error": str(exc)
            }

        except Exception as exc:

            raise HTTPException(
                status_code=500,
                detail="Failed to validate CT series."
            ) from exc

        volume = processed["volume"]

        spacing = processed[
            "voxel_spacing"
        ]

        # --------------------------------------------------------
        # Final response
        # --------------------------------------------------------

        return {
            "case_id": case_id,
            "modality": modality,
            "study_instance_uid": study_uid,
            "series_instance_uid": actual_series_uid,
            "slice_count": len(dicom_files),
            "rows": int(
                volume.shape[1]
            ),
            "columns": int(
                volume.shape[2]
            ),
            "volume_shape": list(
                volume.shape
            ),
            "voxel_spacing": {
                "slice_spacing_mm": float(
                    spacing[0]
                ),
                "row_spacing_mm": float(
                    spacing[1]
                ),
                "column_spacing_mm": float(
                    spacing[2]
                )
            },
            "hu_min": float(
                np.min(volume)
            ),
            "hu_max": float(
                np.max(volume)
            ),
            "hu_mean": float(
                np.mean(volume)
            ),
            "series_status": "valid"
        }


# ============================================================
# HEALTH CHECK
# ============================================================

@app.get("/health")
def health():

    return {
        "status": "healthy",
        "version": "1.0.0"
    }