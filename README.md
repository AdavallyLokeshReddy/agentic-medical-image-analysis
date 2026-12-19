# Governed Agentic Medical Image Analysis & Clinical Workflow

[![Tests](https://github.com/AdavallyLokeshReddy/agentic-medical-image-analysis/actions/workflows/tests.yml/badge.svg)](https://github.com/AdavallyLokeshReddy/agentic-medical-image-analysis/actions/workflows/tests.yml)


**Research basis:** this prototype implements parts of the design described in the manuscript “Governed Autonomy in Medical Imaging: A Safety-Contract Framework for Tool-Using Clinical AI”, submitted for IEEE ICCSAI 2026. The conference has been postponed and a revised date is awaited; the manuscript is not yet published. See [docs/RESEARCH_BASIS.md](docs/RESEARCH_BASIS.md) for what is implemented, partial and not implemented.




> A governed agentic AI architecture for coordinating medical image analysis workflows with verification, uncertainty handling, human oversight, structured reporting, and auditability.



**Status:** Lean v1 complete — research prototype, CT-only

**Live demo:** https://agentic-medical-ai-demo.onrender.com/app/

**Primary focus:** Non-contrast head CT analysis workflow

**Domain:** Medical imaging, governed agentic AI, clinical workflow research

> **Demo limits — read before uploading anything:**
>
> - **Auto-de-identification on upload.** Real CT series are accepted; patient-identifying DICOM header fields (name, ID, birth date, accession, institution, physicians, etc.) are stripped/replaced before storage and original identifiers are never stored. Burned-in pixel text and private-tag content beyond removal are not guaranteed removed — do not upload scans with identifiers burned into the image.
> - The public demo runs a clearly labelled **demo stub, not a real model prediction**. Real model weights (and some external model code) are kept outside this repository and are not part of the public deployment.
> - This is a **research prototype, not a clinically validated or diagnostic system**. MRI and X-ray are future expansion, not completed pipelines.
> - The free-tier demo may take **about a minute to cold-start** after inactivity.
> - There is **no authentication** in Lean v1. `reviewer_id` is free text entered in the workflow; review is workflow-enforced, not identity-verified. Anyone who can reach the demo can create and review synthetic cases.



\---



## Overview



This project explores how agentic AI architectures can coordinate medical image analysis and downstream clinical workflows rather than treating an ML model as an isolated prediction service.



Lean v1 covers **non-contrast head CT analysis** only; additional modalities are future expansion, not completed pipelines.



The system separates and coordinates:



* Medical image preprocessing

* AI model inference

* Evidence generation

* Evidence verification

* Tool selection and dispatch

* Case-state management

* Workflow orchestration

* Human review and escalation

* Structured reporting

* Auditability and persistence



The project follows a **human-in-the-loop design**. AI-generated outputs are treated as evidence that must pass appropriate validation and workflow governance before being used for downstream actions.



> **Important:** This is a research and engineering project, not a clinically validated medical device.



\---



## Why This Project?



A conventional medical AI pipeline often looks like:



```text

Medical Image

    |

    v

ML Model

    |

    v

Prediction

```



That approach can be useful for model evaluation, but real-world clinical workflows involve additional requirements:



* Multiple specialized models and tools

* Different imaging modalities

* Preprocessing requirements

* Evidence validation

* Uncertainty and abstention

* Human review

* Workflow state

* Structured reporting

* Traceability

* Auditability

* Controlled downstream actions



This project investigates how these components can be coordinated through a **governed agentic architecture**.



The goal is not simply to build another image classifier. The goal is to explore how AI models, software tools, verification logic, workflow state, and human oversight can operate together as a controlled system.



\---



## System Architecture



```text

                        +----------------------+

                        |     CT / DICOM       |

                        |        Input         |

                        +----------+-----------+

                                   |

                                   v

                        +----------------------+

                        | Image Preprocessing  |

                        | & Volume Processing  |

                        +----------+-----------+

                                   |

                                   v

                        +----------------------+

                        |    Model Runtime     |

                        | Detection / Segment. |

                        +----------+-----------+

                                   |

                                   v

                        +----------------------+

                        | Evidence Generation  |

                        |   & Verification     |

                        +----------+-----------+

                                   |

                                   v

               +-------------------------------------------+

               |           Governed Orchestrator            |

               |-------------------------------------------|

               | Case State -> Task Graph -> Tools         |

               |       -> Validation -> Review             |

               |                                           |

               | Safety Contracts + Workflow Controls      |

               +-------------------+-----------------------+

                                   |

                   +---------------+---------------+

                   |               |               |

                   v               v               v

            +-----------+   +-----------+   +-----------+

            | Structured|   |  Human    |   |  Audit &  |

            | Reporting |   |  Review   |   | Persistence|

            +-----------+   +-----------+   +-----------+

```



The architecture intentionally separates **model inference** from **workflow governance**.



This makes it possible to reason about what a model produced, whether the evidence is valid, what actions are permitted, whether human review is required, and what happened throughout the case lifecycle.



\---



## Core Engineering Components



### 1. Governed Agentic Orchestration



The orchestration layer coordinates workflow components while keeping execution bounded by explicit state, available tools, safety constraints, and verification requirements.



Key responsibilities include:



* Case state management

* Task graph construction

* Tool registration and discovery

* Tool selection and dispatch

* Workflow lifecycle management

* Human-review handling

* Safety contracts

* Communication between workflow components



The orchestrator is designed to provide controlled workflow coordination rather than unrestricted autonomous execution.



\---



### 2. Case State Management



An imaging case is represented as a stateful workflow rather than a single model request.



Case state can include:



* Case identity

* Input modality

* Body region

* Available evidence

* Selected tools

* Workflow progress

* Verification state

* Review state

* Finalization state



This allows workflow components to operate against a shared representation of the current case.



\---



### 3. Safety Contracts



Safety contracts define constraints around workflow execution.



The architecture considers controls such as:



* Supported modalities

* Body regions

* Approved tools

* Task preconditions

* Permitted operations

* Uncertainty handling

* Abstention

* Escalation

* Retry limits

* Timeouts

* Concurrent tool execution



The objective is to prevent workflow components from performing actions outside their defined operating boundaries.



\---



### 4. Task Graphs



Complex workflows can be represented as bounded sequences of tasks.



A simplified workflow can be represented as:



```text

Inspect Case

   |

   v

Discover Available Tools

   |

   v

Apply Safety Constraints

   |

   v

Build Bounded Tasks

   |

   v

Execute / Evaluate Workflow

   |

   v

Verify Evidence

   |

   +-------> Escalate if Required

   |

   v

Finalize Case

```



This provides a structured representation of workflow dependencies and state transitions.



\---



### 5. Medical Image Processing



The repository contains preprocessing components for medical imaging workflows, including:



* CT preprocessing

* CT volume preprocessing

* Chest CT preprocessing

* Image and volume preparation for downstream inference



These components provide the preprocessing layer between medical imaging inputs and downstream AI model execution.



\---



### 6. AI Model Runtime



The model runtime provides infrastructure for loading and executing AI models used by the imaging workflows.



The project uses:



* Python

* PyTorch

* MONAI

* Medical image processing

* Detection

* Segmentation



Model weights are intentionally kept outside the normal source repository workflow.



\---



### 7. Medical Imaging Tools



The repository contains specialized imaging tool integrations, including workflows related to:



* Intracranial hemorrhage detection

* Brain tumor segmentation

* Lung nodule detection

* Multi-organ segmentation

* Pancreas and tumor segmentation

* Whole-body segmentation



These tools provide specialized capabilities that can be coordinated by the broader workflow architecture.



\---



### 8. Verification & Validation



Verification is treated as a separate engineering concern from model inference.



Testing and verification components cover areas such as:



* Evidence validation

* Workflow transitions

* Safety behavior

* Final-state validation

* Model loading

* Synthetic inference

* Integration workflows

* Regression behavior



The goal is to ensure that AI outputs become actionable only after passing appropriate verification and governance checks.



\---



### 9. Human-in-the-Loop Review



The system includes explicit human-review concepts for cases where automated processing should not proceed without additional validation.



Review can be triggered when:



* Evidence is insufficient

* Validation fails

* Uncertainty requires review

* A workflow reaches a governed review state



This allows the system to distinguish between automated processing and situations requiring human intervention.



\---



### 10. Structured Reporting



Structured reporting components provide a controlled representation of workflow results.



The reporting layer is intended to separate:



```text

AI Evidence

   |

   v

Verification

   |

   v

Workflow Decision

   |

   v

Structured Report

```



This provides a clearer boundary between raw model output and information produced by the overall workflow.



\---



### 11. Auditability & Persistence



The repository contains persistence and audit components for tracking workflow state and important system events.



These include:



* Case persistence

* Audit records

* Repository operations

* Database models

* Workflow state

* Review lifecycle information



The purpose is to make important workflow events and decisions **traceable and reproducible**.



\---



# Current Implementation vs. Roadmap

## Lean v1.0 — governed CT workflow

Lean v1 is the complete deliverable for this project version. Everything
beyond the CT workflow below is documented roadmap, not unfinished v1 work.

Lean v1 is a research/demo prototype, not a clinically validated or
autonomous diagnostic system. Current scope is one CT path:

`create case -> upload DICOM -> inspect series -> analyze -> verification -> governed triage proposal -> structured draft report -> human review -> audit trail`

Cases, analysis evidence, verification, triage proposals, reports,
pending/completed human reviews and audit events persist through SQLAlchemy in eight tables:
`cases`, `evidence`, `human_reviews`, `reports`, `verifications`, `triage`,
`communications`, and `audit_events`. PostgreSQL is used by Docker Compose
and CI. The workflow tests use an isolated SQLite database through the same
models, with synthetic DICOM and a stub ICH tool, so they need no patient
data or model weights.

Analysis is synchronous and one-per-case. Only an `uploaded` case can enter;
success moves it to `requires_review`, and a repeat returns HTTP 409.
Analyze also creates one governed **triage proposal** in the same database
transaction as evidence, verification, report, pending review and audit.
The deterministic workflow rules are: verification not passed, a failed
check, or a missing probability -> `escalate`; passed verification with
any-haemorrhage output >= 0.80 -> `urgent`; >= 0.50 -> `priority`;
otherwise `routine`. Triage is workflow urgency only, not a diagnosis,
treatment decision, or clinical disposition. It always requires human
approval: review `accept` records the approving reviewer/time and a
`triage_approved` audit event, while `modify`/`reject` explicitly leave it
unapproved and record `triage_not_approved`. The
real ICH wrapper loads lazily. Its external `skp` code and weights are not
in this repository, so a clean clone returns HTTP 503 for real analysis
until those are installed. For a deterministic demo, Compose sets
`DEMO_STUB_ICH=1`; the stub is explicitly labelled and is **not a model
prediction**.

### Clean-clone quickstart (Docker)

```bash
git clone https://github.com/AdavallyLokeshReddy/agentic-medical-image-analysis.git
cd agentic-medical-image-analysis
docker compose up --build
```

Then open the custom workstation at `http://localhost:8000/app/`
(`/ui` redirects there), API docs at `http://localhost:8000/docs`, or check:

```bash
curl http://localhost:8000/health
```

For a no-card one-link public demo (Render slim stub service + Neon
PostgreSQL history + private Backblaze B2 DICOM storage), see
[`deploy/RENDER_NEON_B2.md`](deploy/RENDER_NEON_B2.md). Synthetic data only;
the public demo stub is not a model prediction.

### 3-minute demo

In the workstation, create a case (optionally named with a research/demo
label — never a patient name), upload the synthetic slices, inspect the
preview/metadata, run governed analysis, read the verification, triage
proposal and draft report, complete human review, and inspect the audit trail. Every control is
connected to the same FastAPI/PostgreSQL workflow; there is no separate
frontend build or external CDN dependency.

Generate two synthetic CT slices (no patient data), then either use the UI or
run the equivalent API workflow:

```bash
python scripts/make_synthetic_dicom.py
curl -X POST http://localhost:8000/cases \
  -H 'Content-Type: application/json' -d '{"name":"Morning demo batch"}'
# Use the returned case_id below; a fresh database returns CASE-0001.
# Case history (newest first; search by ID, name, or status):
curl 'http://localhost:8000/cases?q=morning&limit=20&offset=0'
curl 'http://localhost:8000/cases?status=completed' 
curl -X POST http://localhost:8000/cases/CASE-0001/upload \
  -F files=@demo-data/slice-1.dcm \
  -F files=@demo-data/slice-2.dcm
curl http://localhost:8000/cases/CASE-0001/series
curl -X POST http://localhost:8000/cases/CASE-0001/analyze \
  -H 'Content-Type: application/json' -d '{}'
curl http://localhost:8000/cases/CASE-0001/report
curl -X POST http://localhost:8000/cases/CASE-0001/review/start \
  -H 'Content-Type: application/json' -d '{}'
curl -X POST http://localhost:8000/cases/CASE-0001/review/accept \
  -H 'Content-Type: application/json' \
  -d '{"reviewer_id":"reviewer-1","comments":["Reviewed demo output."]}'
curl http://localhost:8000/cases/CASE-0001/audit
# Tomorrow: reopen from history search, or load the case ID directly.
curl http://localhost:8000/cases/CASE-0001/analysis
```

Review actions are `start`, `accept`, `modify`, and `reject`. Modify and
reject require a reason and do not approve triage. Accept approves the
triage proposal as part of the same transaction. Human review is always
required; verification and triage do not make the output a diagnosis.

### Lean v1 limitations and roadmap

- CT is the current scope. MRI and X-ray are future expansion, not completed
  or validated pipelines.
- Real model weights, datasets, case files and some external model code are
  outside the public repository.
- Report, pending-review and audit records are database-backed, so review
  can continue after an API restart. Rebuilding the full runtime
  `CaseState` from PostgreSQL remains v1.1 work.
- DICOM files remain on disk and are not part of the database transaction.
- There is no migration framework yet. `INIT_DB=1` creates missing tables
  and applies one additive migration: it adds the nullable `cases.name`
  column to pre-existing databases (`ALTER TABLE cases ADD COLUMN name
  VARCHAR(120)`), leaving existing rows with `NULL`. Run it once when
  upgrading an existing database.
- Case history is shared, not per-user: there are no accounts yet, so
  anyone who can reach the API can list/search cases. Summaries expose
  only ID, label, status, timestamps, file count, triage/review state and
  report availability — never DICOM data or report bodies.
- There is no authentication or identity verification: `reviewer_id` is
  free text, so human review is enforced by the workflow state, not by a
  verified reviewer identity. Identifiers are stripped on upload; do not upload scans with
  identifiers burned into the pixels.
- Triage thresholds are transparent research-workflow rules, not clinically
  validated urgency criteria.
- Authentication, authorization, queues, GPU serving, Kubernetes and hosted
  real-patient-data deployment are out of scope for Lean v1.
- Next steps: restart-state loader, migrations, real-weight deployment
  packaging, auth, MRI/X-ray pathways, and broader clinical-safety
  evaluation.




## Implemented / Under Active Testing



The repository currently contains engineering components for:



* Governed agent orchestration architecture

* Case state management

* Task graph concepts

* Tool registry

* Safety contracts

* Human-review lifecycle

* Evidence objects and verification

* Medical imaging tool integrations

* CT preprocessing components

* Structured reporting

* Database persistence

* Audit structures

* Regression and integration tests

* MONAI-based model workflow integration



## Post-v1 Roadmap



Lean v1 is complete. Possible future work (not part of Lean v1) includes:



* Strengthening the non-contrast head CT workflow

* Expanding governed tool execution under safety constraints

* Improving model-runtime integration

* Improving evidence verification

* Expanding uncertainty handling

* Strengthening human-review workflows

* Expanding structured reporting

* Improving auditability

* Evaluating end-to-end workflow reliability

* Further integrating agentic AI components with specialized imaging models



This distinction is intentional. The repository documents the **current engineering state** rather than presenting planned functionality as completed functionality.



\---



# Technology Stack



## AI / Machine Learning



* Python

* PyTorch

* MONAI

* Computer Vision

* Medical Image Processing

* Object Detection

* Image Segmentation



## Agentic AI



* Governed agent orchestration

* Tool-based workflows

* Task graphs

* Safety-constrained workflow execution

* Verification and validation

* Human-in-the-loop review

* Workflow state management



## Backend



* Python

* FastAPI

* REST APIs

* SQL / PostgreSQL-oriented persistence



## Medical Imaging



* DICOM

* CT volumes

* Medical image preprocessing

* MONAI Model Zoo workflows



## Engineering



* Git

* GitHub

* Pytest

* VS Code

* Jupyter

* Google Colab



\---



# Project Structure



```text

agentic-medical-image-analysis/

|

+-- backend/

|   |

|   +-- agent/

|   |   +-- case\_state.py

|   |   +-- communication.py

|   |   +-- human\_review.py

|   |   +-- orchestrator.py

|   |   +-- review\_lifecycle.py

|   |   +-- safety\_contract.py

|   |   +-- task\_graph.py

|   |

|   +-- database/

|   |   +-- audit.py

|   |   +-- case\_audit.py

|   |   +-- connection.py

|   |   +-- models.py

|   |   +-- persistence.py

|   |   +-- repository.py

|   |

|   +-- model\_runtime/

|   |   +-- inference.py

|   |

|   +-- preprocessing/

|   |   +-- chest\_ct.py

|   |   +-- ct.py

|   |   +-- ct\_volume.py

|   |

|   +-- reporting/

|   |   +-- structured\_report.py

|   |

|   +-- tools/

|   |   +-- brain\_tumor\_segmentation.py

|   |   +-- ich\_detection.py

|   |   +-- lung\_nodule\_detection.py

|   |   +-- multi\_organ\_segmentation.py

|   |   +-- pancreas\_tumor\_segmentation.py

|   |   +-- register\_tools.py

|   |   +-- registry.py

|   |   +-- whole\_body\_segmentation.py

|   |

|   +-- verification/

|       +-- ct2\_verification.py

|       +-- ct3\_verification.py

|       +-- ct4\_verification.py

|       +-- ct5\_verification.py

|       +-- mri1\_verification.py

|       +-- verifier.py

|

+-- backend/models/monai/

|

+-- backend/tests/

|

+-- .gitignore

+-- README.md

```



\---



# Testing



Testing is an important part of the project because the system is designed around workflow-level behavior rather than isolated model predictions.



Test coverage includes areas such as:



* Case state

* Evidence objects

* Verification

* Database models

* Persistence

* Human review

* Workflow lifecycle

* Safety behavior

* Model loading

* Synthetic inference

* Lung nodule detection

* Structured reporting

* Integration workflows

* Regression behavior



The project uses testing to validate both individual components and broader workflow and safety behavior.



\---



# Running Tests



Clone the repository and create a Python virtual environment appropriate for your development environment.



### Windows



```cmd

git clone https://github.com/AdavallyLokeshReddy/agentic-medical-image-analysis.git

cd agentic-medical-image-analysis



python -m venv .venv

.venv\\Scripts\\activate

```



### Linux / macOS



```bash

git clone https://github.com/AdavallyLokeshReddy/agentic-medical-image-analysis.git

cd agentic-medical-image-analysis



python3 -m venv .venv

source .venv/bin/activate

```



Install the pinned CPU build of PyTorch first (Python 3.10 or newer; tested with 3.13), then the remaining dependencies:

```bash
pip install torch==2.8.0 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-dev.txt
```

Run the tests from the repository root:

```bash
python -m pytest
```

### What a fresh clone can and cannot run

Model-wrapper tests run in CI with tiny synthetic DICOM series, fake detector
outputs and randomly initialized tiny networks. They verify preprocessing,
geometry, postprocessing, checkpoint serialization, schemas and governance
plumbing; they do **not** measure trained-model accuracy.

Only tests that genuinely need private assets are **skipped with a stated
reason** instead of failing:

| Needs | Where it comes from | Without it |
| --- | --- | --- |
| PostgreSQL | a local server, set through `DATABASE_URL` (see `.env.example`) | database tests are skipped locally; CI provides PostgreSQL |
| Real model weights (`model.pt`) | MONAI model zoo bundles, kept outside the repo | explicitly labelled genuine checkpoint/inference tests are skipped |
| Real test CT series (`backend/uploads/CASE-LUNG-0001/series`) | local imaging data, kept outside the repo | explicitly labelled genuine lung/CT-2 integration tests are skipped |
| `skp` package | external research code base for the head CT hemorrhage model | the tests that import it are not collected |

`pytest` prints the reason for every skip.

### Database tests

The database tests use fixed IDs and do not clean up after themselves. To make repeated runs reliable, the test session drops and recreates all tables **only** when the database name ends in `_test` (or when `ALLOW_TEST_DB_RESET=1` is set). Use a dedicated test database and never point `DATABASE_URL` at data you care about:

```bash
createdb agentic_medical_ai_test
export DATABASE_URL=postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/agentic_medical_ai_test
python -m pytest
```

The GitHub Actions workflow in `.github/workflows/tests.yml` runs the suite on every push and pull request against a PostgreSQL service.

### Optional: head CT hemorrhage model

`backend/model_runtime/inference.py` imports the external `skp` code base and its trained weights, which are not part of this repository. Without them the head CT hemorrhage tool cannot be loaded, and the end-to-end head CT workflow cannot be run from a fresh clone.

Large model weights, medical datasets, and local uploaded case files are intentionally kept outside the repository.



\---



# Model & Dataset Policy



Large or sensitive artifacts are not committed to the normal source repository.



The `.gitignore` excludes items such as:



```text

*.pt

*.pth

*.onnx

*.safetensors

*.bin



*.dcm

*.nii

*.nii.gz



data/

datasets/

uploads/

outputs/

results/

runs/

artifacts/



.env

```



This keeps the repository focused on source code, configuration, tests, documentation, and reproducible engineering logic.



Model definitions, configuration files, and third-party components may remain in the repository where appropriate and permitted by their respective licenses.



\---



# Medical Safety & Limitations



This project is a **research and engineering system**, not a clinically validated medical device.



It is not intended to:



* Diagnose patients independently

* Replace radiologists or healthcare professionals

* Provide medical advice

* Make autonomous clinical decisions

* Be deployed in a clinical environment without appropriate validation

* Serve as a substitute for regulatory approval or clinical evaluation



Any future clinical use would require appropriate clinical validation, safety evaluation, regulatory review, data governance, and human oversight.



\---



# Research Direction



The project is being developed alongside research into **agentic AI for medical imaging and clinical workflow automation**.



Key research themes include:



* Agentic AI architecture

* Medical imaging workflows

* AI tool orchestration

* Verification

* Safety constraints

* Human-in-the-loop systems

* Clinical workflow automation

* Auditability

* Traceability

* Uncertainty handling

* Human oversight

* Workflow governance



The broader goal is to investigate how agentic systems can move beyond isolated model inference toward **structured, auditable AI-assisted workflows**.



\---



# Current Status



**Lean v1 complete** (research prototype, CT-only; see the demo limits above).



Possible post-v1 priorities include:



* Strengthening the non-contrast head CT workflow

* Improving model-runtime integration

* Expanding evidence verification

* Improving governed agent orchestration

* Expanding human-review workflows

* Improving structured reporting

* Strengthening persistence and auditability

* Expanding automated testing

* Evaluating reliability and uncertainty handling

* Expanding support for additional imaging workflows



\---



# Future Direction



Planned areas of development include:



* More governed tool execution under safety constraints

* Improved model selection and routing

* Better uncertainty-aware workflow decisions

* Expanded multimodal medical imaging support

* Stronger clinical-context retrieval

* Improved agent evaluation

* End-to-end workflow demonstrations

* More comprehensive observability and audit trails



\---



# Disclaimer



This repository is intended for **research, education, and software engineering experimentation in medical AI**.



The system and its outputs should not be used for diagnosis, treatment decisions, or clinical decision-making.



The authors make no claims regarding clinical accuracy, safety, regulatory compliance, or suitability for medical deployment.



\---



# Author



**Adavally Lokesh Reddy**



AI & ML Undergraduate | Medical AI | Agentic AI | Computer Vision



* GitHub: [AdavallyLokeshReddy](https://github.com/AdavallyLokeshReddy)

* LinkedIn: [lokeshreddyadavalli](https://linkedin.com/in/lokeshreddyadavalli/)



\---



## License & Third-Party Components



No root `LICENSE` file is included in this repository at present, so no open-source license is granted for this project's own code yet; that decision is still pending.



This repository may include configuration, documentation, and source components associated with third-party medical AI frameworks and model workflows, including MONAI-based components.



Third-party licenses and attribution requirements remain applicable to their respective components.



Review the relevant third-party licenses and model terms before redistributing or deploying associated components.



