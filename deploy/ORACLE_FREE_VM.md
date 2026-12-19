# Oracle Cloud Always Free VM deployment

This prepares a one-link public **research demo**: white frontend, FastAPI,
PostgreSQL, persistent DICOM uploads, case history, governed triage, report,
human review and audit trail on one Oracle A1 Flex VM.

> **Safety boundary:** synthetic DICOM only. Never upload real patient data.
> The default analysis is the clearly labelled `DEMO_STUB_ICH=1` stub, not a
> model prediction, diagnosis, or clinically validated system. There are no
> user accounts yet, so anyone with the URL can create/list demo cases.

## Architecture

```text
Browser -> Caddy :80/:443 -> FastAPI :8000 -> PostgreSQL :5432
                              |                  (internal only)
                              +-> uploads volume
PostgreSQL data, uploads, and Caddy certificates use named Docker volumes.
```

Only Caddy publishes host ports. PostgreSQL and FastAPI have no host port
mapping. The API image runs as a non-root user, with a read-only root
filesystem, dropped Linux capabilities, healthcheck, restart policy, log
rotation, and CPU/memory/PID limits sized for **2 OCPU / 12 GB RAM**.

Default resource ceilings:

| Service | CPU | Memory |
|---|---:|---:|
| FastAPI | 1.5 | 6 GB |
| PostgreSQL | 1.0 | 2 GB |
| Caddy | 0.5 | 512 MB |

These are ceilings, not reservations; the operating system and Docker still
need headroom.

## 1. Oracle account and VM (Lokesh action)

No account creation or spending is automated by this repository.

1. Create an Oracle Cloud account and complete identity/card verification if
   Oracle requests it. A card check does not make this deployment paid, but
   read every confirmation screen and do not accept paid upgrades.
2. **Choose the home region carefully.** Always Free compute is tied to the
   tenancy home region and changing it later is difficult. Prefer an India
   region if A1 capacity is available; otherwise choose the nearest region
   where you can actually create the A1 instance. Do not assume capacity.
3. Create a Compute instance:
   - Shape: `VM.Standard.A1.Flex` (Ampere ARM64)
   - Size: **2 OCPUs, 12 GB memory** — do not exceed the Always Free pool
   - Image: current **Ubuntu ARM64/aarch64** image
   - Boot volume: stay within the Always Free block-storage allowance
   - Networking: assign a public IPv4 address
   - SSH: generate/upload an SSH public key; keep the private key only on
     your computer and never commit it
4. In the Oracle VCN security list or network security group, allow inbound
   only:
   - TCP 22 from **your IP /32** where possible
   - TCP 80 from `0.0.0.0/0`
   - TCP 443 from `0.0.0.0/0`
   - UDP 443 from `0.0.0.0/0` for HTTP/3 (optional)
5. Do **not** open 5432 (PostgreSQL) or 8000 (FastAPI).
6. Before confirming, verify the instance summary says Always Free eligible
   and estimated cost is zero. Screenshot/save the shape, region, boot-volume
   size and public IP for your records.

### Cost and idle-reclaim guardrails

- Do not create a second A1 instance, larger boot volume, load balancer,
  paid database, or other paid resource without checking the Always Free
  allowance first.
- Set Oracle budget alerts if available, even at a very small threshold.
- Check the Cost Analysis page after creation and periodically afterwards.
- Oracle may reclaim Always Free compute it considers idle. Real demo use,
  updates, backups and monitoring help show use; do not generate artificial
  load merely to evade provider policy.
- Keep off-VM backups because reclaim/termination or account problems can
  still destroy the only copy.

## 2. Bootstrap Ubuntu

SSH to the VM, clone the repository, then run:

```bash
git clone https://github.com/AdavallyLokeshReddy/agentic-medical-image-analysis.git
cd agentic-medical-image-analysis
bash deploy/bootstrap-ubuntu.sh
```

Log out and back in after bootstrap so Docker group membership applies.
The script installs Docker, Compose, Git, UFW, Fail2ban and unattended
upgrades; UFW allows SSH before it is enabled, plus 80/443. Oracle's cloud
firewall and Ubuntu UFW are separate layers — both must allow the ports.

Recommended SSH hardening after key login works:

- disable password SSH login in `/etc/ssh/sshd_config`
- keep one working SSH session open while testing a second login
- restrict Oracle TCP 22 to your current public IP when practical
- install Ubuntu security updates regularly and reboot when required

## 3. Configure secrets and domain

```bash
cp deploy/oracle.env.example deploy/.env
openssl rand -hex 32
nano deploy/.env
chmod 600 deploy/.env
```

Replace `POSTGRES_PASSWORD` with the generated value. `deploy/.env` is
git-ignored and Docker-ignored; never commit or paste it publicly.

For the first deployment, leave `DOMAIN=` empty. The app will be available
over HTTP at `http://<VM_PUBLIC_IP>/app/`.

For HTTPS:

1. Point a domain/subdomain A record to the VM public IPv4 address.
2. Wait for DNS to resolve publicly.
3. Set `DOMAIN=demo.example.com` in `deploy/.env`.
4. Recreate Caddy with the Compose command below. Caddy obtains and renews
   the certificate automatically; certificates persist in `caddy-data`.

Do not set `DOMAIN` before DNS points at the VM, or certificate issuance
will fail and may hit rate limits.

## 4. Build and start

```bash
docker compose --env-file deploy/.env -f compose.oracle.yaml config
docker compose --env-file deploy/.env -f compose.oracle.yaml build api
docker compose --env-file deploy/.env -f compose.oracle.yaml up -d
docker compose --env-file deploy/.env -f compose.oracle.yaml ps
docker compose --env-file deploy/.env -f compose.oracle.yaml logs --tail=100 api postgres caddy
```

Open:

- HTTP fallback: `http://<VM_PUBLIC_IP>/app/`
- HTTPS: `https://<DOMAIN>/app/`
- Health: `/health`
- API docs: `/docs`

Run the full synthetic smoke test:

```bash
bash deploy/smoke-test.sh http://127.0.0.1
# or, after DNS/HTTPS:
bash deploy/smoke-test.sh https://demo.example.com
```

It creates a named synthetic case, uploads two generated slices, analyzes
with the stub, reads the report, completes human review, searches history,
and verifies the audit trail ends with `triage_approved`.

Persistence check:

```bash
docker compose --env-file deploy/.env -f compose.oracle.yaml restart api
curl http://127.0.0.1/health
```

Then search the smoke-test case in Case History. Database rows and uploads
survive container recreation because they are in named volumes. They do not
survive deleting those volumes or losing the VM without an off-VM backup.

## 5. Slim demo vs full ML image on ARM64

Default Oracle settings:

```dotenv
INSTALL_ML=0
DEMO_STUB_ICH=1
```

`INSTALL_ML=0` uses `requirements-demo.txt` and excludes Torch, MONAI,
OpenCV, nibabel, safetensors, Hugging Face Hub and model bundles. That is
the recommended public demo: smaller, faster to build/start, and sufficient
for upload/preprocessing/workflow/verification/triage/report/review/audit.

`INSTALL_ML=1` preserves the full research dependency set. Torch 2.8.0 has
Linux aarch64 wheels, and MONAI is primarily Python, but that does **not**
prove this project's complete model path works on Oracle ARM. The real ICH
path still needs the external `skp` code and private weights, which are not
in this repository or image. Other wrappers may need bundle files/weights
that `.dockerignore` intentionally excludes. Treat full-ML ARM deployment as
an experiment: build it separately, import every required module, run a
private synthetic inference benchmark, and measure RAM/time before switching
`DEMO_STUB_ICH=0`. Never claim real prediction from the stub deployment.

## 6. Upload safeguards

FastAPI enforces these configurable limits while streaming each file:

```dotenv
MAX_UPLOAD_FILES=512
MAX_UPLOAD_FILE_BYTES=33554432
MAX_UPLOAD_TOTAL_BYTES=536870912
```

Defaults are 512 files, 32 MiB/file and 512 MiB/request. Excess returns
HTTP 413 and temporary files are removed. Caddy also caps request bodies at
544 MB. Lower these values for a public portfolio demo if large synthetic
series are unnecessary. Monitor disk use; public unauthenticated uploads can
fill the VM even with per-request limits.

## 7. Backup, restore, update and rollback

Create a database + uploads backup:

```bash
bash deploy/backup.sh
```

Copy `backups/<timestamp>/` off the VM (for example with `scp`/`rsync` to
your computer or private object storage). Test restore before relying on it.

Restore is destructive and requires explicit confirmation:

```bash
bash deploy/restore.sh backups/<timestamp> --yes
bash deploy/smoke-test.sh http://127.0.0.1
```

Update code safely:

```bash
bash deploy/update.sh origin/main
bash deploy/smoke-test.sh http://127.0.0.1
```

`update.sh` refuses tracked local changes, records the previous revision,
backs up first, fetches, checks out the target revision, rebuilds and starts
the stack. Roll back code without deleting volumes:

```bash
bash deploy/rollback.sh
# or bash deploy/rollback.sh <git-revision>
```

Code rollback does not automatically roll back database schema/data. Restore
a backup only if an update corrupted data or a schema change is incompatible.

Suggested operations rhythm:

- daily/weekly: `bash deploy/backup.sh`, then copy backup off VM
- weekly: check `docker compose ... ps`, disk (`df -h`), logs and Oracle cost
- monthly: apply Ubuntu updates, review SSH/firewall rules, test a restore
  on a disposable environment if possible
- before interviews/demos: open the URL, run smoke test, confirm stub and
  synthetic-only warnings are visible

## 8. Security checklist

- [ ] Oracle ingress: 22 restricted where possible; only 80/443 public
- [ ] UFW enabled with OpenSSH, 80/tcp, 443/tcp, optional 443/udp
- [ ] SSH key login works; password login disabled after testing
- [ ] `deploy/.env` is mode 600, unique password, never committed
- [ ] PostgreSQL/FastAPI ports are not published on the host
- [ ] HTTPS domain configured, or HTTP clearly treated as temporary
- [ ] Synthetic-only + demo-stub warnings visible in the UI
- [ ] Upload limits reviewed for expected demo traffic
- [ ] Backups copied off VM and restore procedure understood
- [ ] Oracle cost page checked; no paid resources accidentally created
- [ ] No real patient data, model weights, private keys or secrets in Git

## Troubleshooting

```bash
docker compose --env-file deploy/.env -f compose.oracle.yaml ps
docker compose --env-file deploy/.env -f compose.oracle.yaml logs --tail=200
docker system df
df -h
sudo ufw status verbose
curl -v http://127.0.0.1/health
```

- **Site unreachable:** check Oracle security list, UFW, Caddy logs and DNS.
- **HTTPS fails:** confirm DNS points to this VM and ports 80/443 are open.
- **API unhealthy:** check `DATABASE_URL` password consistency and Postgres
  health/logs. Changing `POSTGRES_PASSWORD` after first initialization does
  not change the existing database user's password automatically.
- **Upload 413:** check FastAPI/Caddy limits above.
- **Disk full:** inspect Docker volumes/logs/backups before deleting anything;
  never run `docker compose down -v` unless you intend to destroy demo data.
