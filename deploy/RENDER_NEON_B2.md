# No-card deployment: Render + Neon + Backblaze B2

One public link serves the white frontend and FastAPI workflow. Neon keeps
case history/report/review/audit records; a **private** Backblaze B2 bucket
keeps DICOM objects across Render restarts. The slim image excludes
Torch/MONAI/model bundles and runs the clearly labelled demo stub.
**Synthetic data only — never upload real patient DICOM or other protected
health information (PHI) to this public demo.**

Live demo: https://agentic-medical-ai-demo.onrender.com/app/ — a research
prototype (CT-only) running a clearly labelled demo stub, **not a real model
prediction**; real model weights are outside this repository and deployment.
The free-tier service may take about a minute to cold-start after inactivity.
There is no authentication: `reviewer_id` is free text, so review is
workflow-enforced, not identity-verified.

Cloudflare R2 is not used: activating R2 asks for payment details even
inside its free limits. Backblaze B2's first 10 GB are free and no credit
card is required to start; its S3-compatible API works with the app's
generic `S3_*` settings.

```text
Browser -> Render Docker web service (frontend + FastAPI, stub)
              |-> Neon PostgreSQL (history, evidence, triage, report, review, audit)
              `-> private B2 bucket (DICOM objects; temp download per request)
```

Do the three accounts in this order: **Neon → Backblaze B2 → Render**.
Secrets go only into Render environment variables — never into chat,
GitHub, or this repository.

## 1. Neon PostgreSQL (no card)

1. Create a Neon account/project; choose a region near Singapore if offered.
2. Copy the **pooled** connection string. It looks like
   `postgresql://...-pooler.../dbname?sslmode=require`.
3. Keep it secret; it becomes Render's `DATABASE_URL`. The app also forces
   `sslmode=require` for hosted PostgreSQL and uses a tiny connection pool.

## 2. Backblaze B2 bucket (private, no card to start)

1. Create a Backblaze account and enable **B2 Cloud Storage**. The first
   10 GB of storage are free and no credit card is required to start.
2. Under **B2 Cloud Storage → Buckets**, create a bucket, e.g.
   `agentic-medical-demo-<unique-suffix>` (bucket names are globally
   unique; use lowercase letters, numbers, and hyphens). Set **Files in
   Bucket** to **Private**. Never make it public — the API downloads
   objects server-side, so no public URL is needed.
3. Before deploying, open **Caps & Alerts** and set storage/download caps
   and email alerts at or below the free allowance, so a busy demo cannot
   quietly run up charges. Usage beyond the free tier is billed only if
   you later add a payment method and raise the caps.
4. Note the bucket's **Endpoint** shown in the console. It has the form
   `https://s3.<region>.backblazeb2.com`, for example
   `https://s3.us-west-004.backblazeb2.com`. Copy your account's exact
   endpoint; do not guess the region.
5. Under **B2 Cloud Storage → Application Keys**, click **Add a New
   Application Key**:
   - Name it, e.g. `render-medical-demo`.
   - **Allow Access to Bucket(s):** select only the bucket from step 2
     (not *All*), and tick **Allow List All Bucket Names** if shown, so
     S3 SDK bucket checks work with the bucket-scoped key.
   - **Type of Access:** **Read and Write**.
   - Leave the duration/expiry empty so uploads do not stop silently.
   - Do **not** use the master application key for the deployment.
6. Copy the new key immediately — the `applicationKey` is shown only once.
   Record these values for Render:
   - `S3_BUCKET` = bucket name from step 2
   - `S3_ENDPOINT_URL` = `https://s3.<region>.backblazeb2.com`
   - `AWS_REGION` = the B2 region inside that endpoint, e.g.
     `us-west-004` — **not** `auto` (that was the R2 value)
   - `AWS_ACCESS_KEY_ID` = the B2 **keyID**
   - `AWS_SECRET_ACCESS_KEY` = the B2 **applicationKey**

## 3. Render web service (no card)

1. Create a Render account with GitHub and choose **New → Blueprint**.
2. Select this repository. Render reads `render.yaml`: free Docker service,
   Singapore region, slim build (`INSTALL_ML=0`), `/health` check.
3. When prompted, enter the environment variables from steps 1–2:
   `DATABASE_URL`, `S3_BUCKET`, `S3_ENDPOINT_URL`, `AWS_REGION`,
   `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`. Confirm plan is **Free**
   before applying.
4. Wait for the build/deploy, then open `https://<service>.onrender.com/app/`.

Free Render services sleep after inactivity, so the first request can take
about a minute. Later requests use the tiny no-build frontend and should be
fast. Upload limits default to 512 files, 32 MiB/file, 512 MiB/request.

## 4. Verify (smoke test)

Generate synthetic slices locally (`python scripts/make_synthetic_dicom.py`,
needs pydicom/numpy) or reuse existing synthetic files, then:

```bash
bash deploy/smoke-test.sh https://<service>.onrender.com
```

It checks health/UI, creates a named synthetic case, uploads two slices,
analyzes with the stub, reads report/history/audit, and completes review.
Then restart/redeploy the Render service and confirm the same case still
appears in history with series/preview/report available — that proves Neon +
B2 persistence across Render's ephemeral filesystem.

## Operations and limits

- Updates: merge to `main`; Render auto-deploys. Roll back from Render's
  Deploys page by redeploying the previous successful deploy.
- Backups: Neon point-in-time restore depends on plan; export important demo
  data manually. B2 objects persist until deleted; add a bucket lifecycle
  rule if you want old synthetic uploads expired automatically, and keep
  the Caps & Alerts from step 2 in place.
- Security: bucket stays private; the API downloads objects server-side to a
  temporary directory and deletes them after each request. There is no user
  auth in Lean v1, so anyone with the link can create synthetic cases and
  review them — share accordingly and never use real patient data.
- Real model: not in this deployment. Real ICH inference needs the external
  `skp` code/weights on a suitable private worker; GitHub storage alone does
  not execute models.
