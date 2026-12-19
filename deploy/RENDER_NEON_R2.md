# No-card deployment: Render + Neon + Cloudflare R2

One public link serves the white frontend and FastAPI workflow. Neon keeps
case history/report/review/audit records; a **private** R2 bucket keeps DICOM
objects across Render restarts. The slim image excludes Torch/MONAI/model
bundles and runs the clearly labelled demo stub. **Synthetic data only —
never upload real patient DICOM to this public demo.**

```text
Browser -> Render Docker web service (frontend + FastAPI, stub)
              |-> Neon PostgreSQL (history, evidence, triage, report, review, audit)
              `-> private R2 bucket (DICOM objects; temp download per request)
```

## 1. Neon PostgreSQL (no card)

1. Create a Neon account/project; choose a region near Singapore if offered.
2. Copy the **pooled** connection string. It looks like
   `postgresql://...-pooler.../dbname?sslmode=require`.
3. Keep it secret; it becomes Render's `DATABASE_URL`. The app also forces
   `sslmode=require` for hosted PostgreSQL and uses a tiny connection pool.

## 2. Cloudflare R2 bucket (private)

1. Create a Cloudflare account, open R2, create a bucket, e.g.
   `agentic-medical-demo`. Do **not** enable public access/custom domain.
2. Create an R2 API token scoped to Object Read & Write for that bucket only.
3. Record: bucket name, S3 endpoint
   `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`, Access Key ID and Secret
   Access Key. Secrets go only into Render environment variables.

> Card fallback: if Cloudflare asks for a card to enable R2 and you cannot
> provide one, stop — do not use a public bucket. Options: (a) deploy with
> `STORAGE_BACKEND=local` and accept uploads disappearing on Render restart
> while Neon history/report/audit persist (label the demo accordingly), or
> (b) use another private S3-compatible store you can open without a card
> (for example Supabase Storage's S3 endpoint, checking its current free
> limits/pausing rules first) and set the same `S3_*` variables.

## 3. Render web service (no card)

1. Create a Render account with GitHub and choose **New → Blueprint**.
2. Select this repository. Render reads `render.yaml`: free Docker service,
   Singapore region, slim build (`INSTALL_ML=0`), `/health` check.
3. When prompted, enter the secret environment variables:
   `DATABASE_URL`, `S3_BUCKET`, `S3_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID`,
   `AWS_SECRET_ACCESS_KEY`. Confirm plan is **Free** before applying.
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
R2 persistence across Render's ephemeral filesystem.

## Operations and limits

- Updates: merge to `main`; Render auto-deploys. Roll back from Render's
  Deploys page by redeploying the previous successful deploy.
- Backups: Neon point-in-time restore depends on plan; export important demo
  data manually. R2 objects persist until deleted; add a bucket lifecycle
  rule if you want old synthetic uploads expired automatically.
- Security: bucket stays private; the API downloads objects server-side to a
  temporary directory and deletes them after each request. There is no user
  auth in Lean v1, so anyone with the link can create synthetic cases and
  review them — share accordingly and never use real patient data.
- Real model: not in this deployment. Real ICH inference needs the external
  `skp` code/weights on a suitable private worker; GitHub storage alone does
  not execute models.
