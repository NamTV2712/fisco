# FiSco operator runbook

[Docker pilot](#run-the-docker-pilot) · [Windows demo](#getting-started) · [Refresh PostgreSQL](#refreshing-postgresql) · [Offline checks](#offline-checks) · [Troubleshooting](#common-startup-errors)

## Run the Docker pilot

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

## Getting Started

On Windows, `demo.ps1` starts the single-user research UI on `127.0.0.1:8765`. The current
starter workspace is the internal PG/Cisco FY2026 regression cohort in
`data/acceptance-2026-v2`; it is not the independent PFGC final-acceptance
cohort. The default backend uses PostgreSQL 17 for metadata and ranked search. The frozen bundle supplies the source documents. Groq `openai/gpt-oss-120b` handles eligible narrative answers and translation. Financial
lookups, calculations, citations and verification run in the application.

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

**With PostgreSQL**, use an existing PostgreSQL 17 database with pgvector and set `METADATA_POSTGRES_DSN`, or start a local database with Docker. This example matches the development credentials in [`.env.example`](../.env.example) and binds the port to loopback.

```powershell
docker run -d --name fisco-postgres -p 127.0.0.1:5432:5432 `
  -e POSTGRES_USER=filingscope -e POSTGRES_DB=filingscope `
  -e POSTGRES_PASSWORD=filingscope -v fisco-pgdata:/var/lib/postgresql/data `
  pgvector/pgvector:pg17

docker exec fisco-postgres pg_isready -U filingscope -d filingscope
```

Once `pg_isready` reports that the database accepts connections, launch the workspace. On later starts, use `docker start fisco-postgres` if the container has stopped.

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
