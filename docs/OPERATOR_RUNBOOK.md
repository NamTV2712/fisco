# FiSco operator runbook

[Docker workspace](#run-the-docker-workspace) · [Docker pilot](#run-the-docker-pilot) · [Windows demo](#getting-started) · [Refresh PostgreSQL](#refreshing-postgresql) · [Offline checks](#offline-checks) · [Troubleshooting](#common-startup-errors)

## Run the Docker workspace

Use Docker with Compose supporting `include` and `up --wait`. The [root stack](../compose.yaml) runs the UI and streaming API in `workspace` with PostgreSQL 17 and pgvector in `postgres`. This single-user application has no sign-in. Keep the published ports on loopback.

1. From the repository root, create a private `.env` from [the example](../.env.example) if needed. Choose a unique `FILINGSCOPE_DB_PASSWORD` before creating the database. The workspace connects to `postgres:5432` internally. The host DSN is for native clients.
2. Supply the verified `.local/filingscope/active.json`, its sibling `generations/` directory and the pinned Nomic model in the host Hugging Face Hub cache. Compose mounts all three read-only. Set `FISCO_HF_HUB` to override `~/.cache/huggingface/hub`. On Windows, [first launch](#first-launch) with `-LocalOnly` prepares these files. Stop that process before starting Compose. If the model cache and frozen index already exist, the following command installs the demo generation without hosted inference.

```sh
uv run --locked python -m scripts.prepare_demo_bundle --source data/acceptance-2026-v2 --pointer .local/filingscope/active.json --generations-root .local/filingscope/generations
```

Start and inspect the stack. Open [the workspace](http://127.0.0.1:8765) and check [the enabled providers](http://127.0.0.1:8765/api/workspace).

```sh
docker compose up -d --build --wait
docker compose ps
docker compose logs --tail 30 workspace
```

- Set `FISCO_LIVE_SEC=1` and a real `SEC_USER_AGENT` for EDGAR discovery. Vietnam support can fetch reports on demand. Cached reports and uploads live in the project volume `workspace_data`, separate from the host cache.
- Leave `GROQ_API_KEY` empty for local guides, filing search and supported research. Use English for frozen SEC questions in this mode. With a key, hosted help can send the current question, recent turns and relevant guides to Groq. Set `FISCO_ASSISTANT_LLM=0` for local help only. The Compose writer and assistant share limits of 100 calls and USD 1 per process, subject to token limits. Translation has separate accounting. Restarting resets in-memory limits.
- Set `FISCO_LLM_NLU=1` with a Groq key to let Compose send unresolved Live SEC and Vietnam questions for structured interpretation. This is off by default. Both providers share a separate `FISCO_NLU_MAX_CALLS` allowance of 20 model requests per workspace process, including compatibility retries. When exhausted, direct lookups still work. The model proposes a plan. Filing evidence supplies the values.
- For scanned Vietnam reports, install the verified `PP-OCRv5_mobile_det` and `latin_PP-OCRv5_mobile_rec` directories under `.local/vn-pilot/models/`. Run `docker compose -f compose.yaml -f deploy/compose.ocr.yml up -d --build --wait` and use the same file flags for subsequent operations.
- If credentials are split across files, use `docker compose --env-file .env --env-file .local/compose.env` before the file flags and subcommand. Keep the original database password for an existing volume.
- Use `docker compose stop` to stop the stack and preserve data. The pilot uses independent volumes and the same default host ports. Stop one before starting the other or change the workspace ports using `FISCO_WORKSPACE_PORT` and `PGPORT`.

## Run the Docker pilot

For deployments from GitHub Container Registry, see [Release the Docker pilot](#release-the-docker-pilot).

From the repository root, supply these variables to [Compose](../deploy/docker-compose.yml) through your shell or a private environment file.

| Setting | Value |
|---|---|
| `FILINGSCOPE_DB_PASSWORD`, `FILINGSCOPE_SESSION_SECRET` | A database password and a separate random session secret of at least 32 characters. |
| `FILINGSCOPE_PUBLIC_ORIGIN` | Browser origin without a trailing slash, for example `http://127.0.0.1:8765` on loopback. Use HTTPS outside loopback. |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | Confidential client with redirect URI `<public-origin>/auth/callback`. |
| `SEC_USER_AGENT` | Project and real contact email for EDGAR. For a cached replay, set `FILINGSCOPE_SEC_OFFLINE=1` instead. |

Start from the repository root. The following commands assume the variables above are exported in your shell and the default host port is available.

```sh
docker compose -f deploy/docker-compose.yml up -d --build --wait
curl -fsS http://127.0.0.1:8765/health/ready
```

The [entry point](../scripts/run_enterprise_pilot.py) migrates PostgreSQL at startup. Grant membership using the user's stable OIDC subject, replacing `SUBJECT` below. The default workspace is `pilot`.

```sh
docker compose -f deploy/docker-compose.yml exec api .venv/bin/python -m scripts.run_enterprise_pilot grant SUBJECT analyst
```

Sign in at the configured origin. The [pilot API](ARCHITECTURE.md#end-to-end-query-execution) queues research jobs for the worker. Readiness checks database access. It does not exercise OIDC login, worker completion or live EDGAR access. Compose binds the API and PostgreSQL to loopback by default. Stop the demo before using the same API port. Use a reverse proxy for an external HTTPS origin.

The image caches the tokenizer during the build. The API reads the shared Vietnam cache without creating directories or writing extraction results. The worker owns writes. Use `/research/query` under the workspace API for either market. Watchlists and comparisons require `US_SEC`. The `/vn/` routes require Vietnam filings. Retry a comparison with the same body and `Idempotency-Key` to retrieve its job ID.

For a deployment check, submit a comparison with a quarter such as `Q3 FY2026` in `requested_period`. The SEC peer grid uses fiscal quarters. An annual label such as `FY2026` can produce `period_unavailable`. For an ambiguous company, submit its original query and one of the returned candidate CIKs. A successful selection creates a new revision at the original cutoff.

Check both the job status and `result_json.status`. A `COMPLETED` job can report `UNAVAILABLE` if the offline SEC cache lacks the required files. Populate the cache or enable EDGAR access, then use a **new** idempotency key for a fresh attempt.

## Release the Docker pilot

[FiSco CI](../.github/workflows/backend.yml) installs the locked frontend dependencies, type-checks and builds the React assets, and builds one Linux amd64 pilot image. It starts the API, PostgreSQL and offline worker and probes readiness, the pilot home page and JavaScript. The pilot serves its authenticated interface. The React workspace uses a [separate launcher](#run-the-docker-workspace).

Only pushes to `main` publish to GHCR, after all four CI jobs pass. The publish job loads the tested image, checks the revision label and pushes `ghcr.io/<owner>/<repository>:sha-<full-commit>`. Copy the **digest** from the job summary. The transfer artifact expires after one day. If it expires before publication, rerun all CI jobs for that push.

### Prepare staging and production

1. Provision separate Linux amd64 hosts with Bash, OpenSSH, `flock`, Docker Engine and Compose v2 supporting `include` and `up --wait`. Give a dedicated deploy account Docker access and write access to `/opt/fisco`. Treat this account as privileged. For a private package, sign in to GHCR on each host as that account with read-only package access.
2. Place [docker-compose.yml](../deploy/docker-compose.yml) and [compose.postgres.yml](../deploy/compose.postgres.yml) in `/opt/fisco/deploy/`. Keep the [pilot settings](#run-the-docker-pilot) in `/opt/fisco/.env` with mode 600, including a unique, stable `COMPOSE_PROJECT_NAME`. Keep the same project name and volumes when adopting an existing stack. Leave `FISCO_PILOT_IMAGE` unset. The deployment supplies it. Review and install Compose changes on the hosts before deploying a release that needs them.
3. Create GitHub environments `staging` and `production`, restrict deployments to `main` and require production review. Set environment variables `DEPLOY_HOST` (hostname) and `DEPLOY_USER` (SSH account). Store `SSH_PRIVATE_KEY` and `SSH_KNOWN_HOSTS` as environment secrets. Use a separately verified host key and different credentials per environment. The runner needs SSH access on port 22. Keep the application bound to loopback behind an HTTPS proxy.

### Deploy and recover

Run [FiSco CD](../.github/workflows/deploy.yml) from Actions on `main`. Paste the full `sha256:…` digest. The default runs staging only. Select **production** to promote that same digest after staging passes and the environment approval is granted. CI never starts a deployment automatically.

The [rollout script](../deploy/rollout.sh) pulls the candidate before replacing services and uses Compose with `--no-build`. A failed startup, HTTP probe or worker check triggers a retry with the prior running API image for both application services. The job stays red even if recovery succeeds. On a first deployment there may be no prior image. For manual recovery, dispatch CD with a known healthy digest and inspect `docker compose -f deploy/docker-compose.yml ps` from `/opt/fisco` on the host.

Plan for a short interruption during replacement. Image rollback does not revert database migrations, environment settings or volumes. Back up data before schema changes and check that the previous image can run against the new schema.

## Getting Started

On Windows, `demo.ps1` starts the single-user research UI on `127.0.0.1:8765`. The current
starter workspace is the internal PG/Cisco FY2026 regression cohort in
`data/acceptance-2026-v2`; it is not the independent PFGC final-acceptance
cohort. The default backend uses PostgreSQL 17 for metadata and ranked search. The frozen bundle supplies the source documents. Groq `openai/gpt-oss-120b` handles eligible narrative answers and translation. Financial
lookups, calculations, citations and verification run in the application.

The optional workspace assistant shares the configured Groq writer's model and call, token and cost limits. Set `FISCO_ASSISTANT_LLM=0` to disable hosted help. The assistant falls back to local help when the writer is unavailable, its budget is exhausted or `FISCO_ASSISTANT_MODEL` selects a different model.

This demo binds to loopback and accepts one active research request. Do not
publish the port through a reverse proxy or expose it to a network.

### First launch

Use PowerShell from the repository root with Python 3.12 and [uv](https://docs.astral.sh/uv/) 0.11.28 or newer. To inspect results without installing anything, open the [recorded retrieval replay](DEMO_COMPARISON_REPLAY.md).

```powershell
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

Set `GROQ_API_KEY` in `.env`. The [launcher](../demo.ps1) checks it in every mode, including `-LocalOnly`, and enables a hosted writer with a USD 20 process budget. Set `SEC_USER_AGENT` to a project name and real contact email for the first SEC download and for `-LiveSEC`. Initial setup can download packages, model weights and filings.

**Without PostgreSQL**, run the following command. `-LocalOnly` switches storage and retrieval to files. Hosted generation, translation and on-demand filing downloads can still use the network.

```powershell
.\demo.ps1 -LocalOnly
```

**With PostgreSQL**, use an existing PostgreSQL 17 database with pgvector or start only the Compose database. Set `METADATA_POSTGRES_DSN` to match the host port, user, password and database. URL-encode special characters in the credentials.

```powershell
docker compose up -d --wait postgres
docker compose exec -T postgres pg_isready -U filingscope -d filingscope
```

Once the database accepts connections, launch the native workspace.

```powershell
.\demo.ps1
```

Open [the workspace](http://127.0.0.1:8765) and ask *What were The Procter & Gamble Company's total assets in FY2026?* Check [`/api/workspace`](http://127.0.0.1:8765/api/workspace) for the active backends and enabled sources. Use `Ctrl+C` before switching modes.

| Launcher option | Effect |
|---|---|
| `.\demo.ps1 -LiveSEC` | Enable EDGAR discovery alongside the frozen and Vietnam modes. |
| `.\demo.ps1 -ResearchLab -LocalOnly` | Compare retrieval policies on the same frozen generation. |
| `.\demo.ps1 -Rollback` | Revalidate and restore a previous demo generation if one exists. |

### Replay an existing bundle without Groq

If the Python environment, model cache and active demo generation are already present, start the local server directly. Use English for frozen questions because the demo's Vietnamese translation requires Groq.

```powershell
.\.venv\Scripts\python.exe -m scripts.run_local_research `
  --active-pointer .local/filingscope/active.json `
  --metadata-backend local --retrieval-backend local --no-llm-nlu
```

### Filing coverage and background indexing

The workspace synchronizes the active SEC index and public Vietnam cache on startup even when PostgreSQL already contains other filings. It keeps original PDFs on the data volume. The Vietnam reader checks PostgreSQL for an extraction with the matching document hash, parser, model and rules version, then checks disk. Missing scans may still require OCR. A PDF count alone says nothing about verified financial cells.

With the OCR override and models configured, run the following after building the workspace. The job resumes from cached public PDFs, checks their hashes, and indexes extracted cells. It uses CPU and does not call Groq.

```powershell
docker compose -f compose.yaml -f deploy/compose.ocr.yml --profile index up -d vn-index
docker compose -f compose.yaml -f deploy/compose.ocr.yml --profile index logs --tail 20 vn-index
```

To revisit unresolved cells, run a one-off job after the indexer finishes. The first command rechecks affected statement pages and reads any loan-quality tables in saved OCR pages. The second also scans up to 12 pending pages in one public PDF. Replace the placeholder with its registered source ID. Repeat the bounded command to advance through a long scanned report.

```powershell
docker compose -f compose.yaml -f deploy/compose.ocr.yml --profile index run --rm vn-index .venv/bin/python -m scripts.sync_vn_filings --repair
docker compose -f compose.yaml -f deploy/compose.ocr.yml --profile index run --rm vn-index .venv/bin/python -m scripts.sync_vn_filings --repair --source-id "<source_id>" --notes-pages 12
```

Repair preserves previously verified records and skips conflicting columns. Compare the before and after counts per filing and check the final failure list. Some cells can still lack corroborating rows or readable numbers. For supported annual bank notes, the reader checks the date and unit, rereads all five loan groups and their total, then requires an exact sum before using groups 3–5 in the NPL ratio. Other layouts may still require review. Back up PostgreSQL and the matching `workspace_data` volume before moving to a new host. An image rebuild alone does not transfer the cached PDFs, disclosure registry or page OCR.

In **Research**, choose **U.S. archive** to query the optional historical collection. Selecting a particular PDF restricts evidence to that document. Leave the selector on automatic to allow the archived Company Facts snapshots through December 2024. Use Live SEC for newer disclosures. The archive and active bundle use separate document lists in PostgreSQL.

To restore an existing archive, mount its label-free files under `.local/filingscope/archive` in the workspace volume. The importer expects `pdfs/<document_id>.pdf`, `pdfs.json` mapping document IDs to bare SHA-256 digests, and the pinned P1 corpus, embedding JSONL files and manifests in `index/`. The reader also needs `pages.jsonl`, a `run_manifest.json` with the page and PDF digests, and the matching SEC snapshots in `sec/`. With a migrated database, run `docker compose exec workspace .venv/bin/python -m scripts.import_filing_archive`, then restart the workspace. Check `/api/workspace` for the enabled collection and per-market counts. These steps do not import predictions or grading data.

### Refreshing PostgreSQL

After the demo index exists, use the [backfill CLI](../scripts/backfill_postgres_metadata.py) to import an updated bundle or newly extracted Vietnam cells. Set `METADATA_POSTGRES_DSN` in the **shell** for this CLI. The example uses the local Docker database above.

```powershell
$env:METADATA_POSTGRES_DSN = "postgresql://filingscope:filingscope@127.0.0.1:5432/filingscope"
uv run --locked --extra enterprise python -m scripts.backfill_postgres_metadata `
  --sec-chunks data/acceptance-2026-v2/index/corpus_chunks.jsonl `
  --vn-cache-dir .local/vn-pilot `
  --include-embeddings --verify-idempotency
```

The command imports existing text and embeddings, runs the upsert twice, compares row counts and reports metadata parity. Point `--sec-chunks` at the matching index if you use another generation.

### Offline checks

Install dependencies first. The [offline runner](../scripts/run_offline_checks.py) guards outbound sockets and skips live-network tests. It does not need a Groq key.

```powershell
uv sync --locked --python 3.12
$env:METADATA_BACKEND = "local"
$env:RETRIEVAL_BACKEND = "local"
.\.venv\Scripts\python.exe -m scripts.run_offline_checks
```

## Normal session and restart

On first launch, the script installs locked dependencies, warms the tokenizer and Nomic model, and prepares the source bundle if the freeze file is absent. It copies label-free runtime files into an immutable generation under `.local/filingscope/generations/`, validates the runtime and atomically publishes `.local/filingscope/active.json`.


- Keep the PowerShell window open while using the UI. Press `Ctrl+C` there to
  stop the server.
- Rerun the same launcher command and flags for a warm restart. The launcher validates the frozen
  active pointer once at startup. It stays on that immutable generation for
  the process lifetime; restart after promotion or rollback. The local Nomic
  embedding cache is used offline; Groq still needs network access for eligible
  generation or translation.
- Check `http://127.0.0.1:8765/api/workspace` if the UI does not show the
  expected bundle, companies or retrieval policy.
- Only one research request runs at a time. An overlapping request returns
  HTTP 409 with a retry message. Wait for the active request to finish, then
  submit again.
- A terminal `error` event means the request could not finish. Retry after
  checking the server console and provider connectivity. A closed browser
  request does not guarantee cancellation; the server notices it at the next
  progress or terminal write and releases the request slot.
- `ABSTAIN` and `UNSUPPORTED` are answer dispositions, not server failures.
  Read the displayed evidence gaps and use a narrower question or an available
  filing period.

## Bundle update and rollback

Do not edit PDFs, indexes, page caches or manifests in place. Stop the current
server before changing source artifacts. Build a fresh generation from the
registered PG/Cisco runtime source; the builder copies only the explicit
runtime allowlist and excludes questions, labels, scoring files and freeze
receipts:

```powershell
uv run --locked python -m scripts.prepare_demo_bundle --source data/acceptance-2026-v2 --pointer .local/filingscope/active.json --generations-root .local/filingscope/generations
```

The builder hashes the corpus and runtime payload, loads the candidate with
`load_filing_runtime`, and publishes the pointer with a same-directory atomic
replace. A failed build leaves the active pointer unchanged. Restart the demo
to use the new generation. To revalidate and reactivate the previous
generation, run `./demo.ps1 -Rollback`; this also starts the server on the
restored generation. Keep generation directories immutable and on the same
volume as the pointer.

The frozen demo accepts only the exact, label-free PG/Cisco FY2026 runtime inventory.
Its `--bundle` diagnostic option applies the same allowlist. PFGC FY2026 is
reserved for independent final acceptance and is rejected even if its folder
is renamed. Do not run PFGC predictions or scoring until an independent
reviewer signs the exposure review and freezes the questions, gold and rubric.
Use the dedicated benchmark CLI for evaluation inputs, not the UI server.

## Common startup errors

| Message or symptom | Operator action |
|---|---|
| `Install uv ...` | Install `uv`, reopen PowerShell and run `.\demo.ps1` again. |
| `Set GROQ_API_KEY ...` | Add a valid key to `.env` or the environment, then restart. Do not paste the key into the chat or commit `.env`. |
| `SEC_USER_AGENT must include ... real contact email` | Configure `SEC_USER_AGENT` with the project name and a contact email, then rerun acquisition. |
| Model download or tokenizer cache failure | Allow network access for first-time setup and rerun the launcher. Check that global offline variables are not preventing model download during setup. |
| `A source PDF differs from the filing corpus` or a PDF endpoint HTTP 409 | Stop the server and restore the pinned bundle. Do not replace only the PDF or index file. |
| Active pointer, corpus, runtime receipt or payload hash validation fails | Leave the generation untouched. Stop the server, try `./demo.ps1 -Rollback`, or rebuild from the registered PG/Cisco source and inspect the validation error. |
| HTTP 409 from `/api/research` | Another request is active. Wait and retry. |
| Terminal research error or Groq timeout | Check provider connectivity and the server console; retry after the active request ends. |

## Release checks still open

The current Windows worktree has passed local API and regression checks, but a
clean-host installation, warm restart on that host, interrupted bundle update
and restore, and browser-driven four-flow rehearsal are still outstanding.
Record the host, bundle and code fingerprints, route latency and provider usage
when closing those checks. See the [implementation progress](IMPLEMENTATION_PROGRESS.md)
for receipts and current acceptance gates.
