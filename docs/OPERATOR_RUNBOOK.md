# FilingScope Windows demo operator runbook

Updated: 2026-11-23

## What this runs

`demo.ps1` starts the single-user research UI on `127.0.0.1:8765`. The current
starter workspace is the internal PG/Cisco FY2026 regression cohort in
`data/acceptance-2026-v2`; it is not the independent PFGC final-acceptance
cohort. The application uses local frozen filing indexes and Groq
`openai/gpt-oss-120b` for eligible narrative answers and translation. Financial
lookups, calculations, citations and verification run in the application.

This demo binds to loopback and accepts one active research request. Do not
publish the port through a reverse proxy or expose it to a network.

## First launch

1. Install `uv` and copy `.env.example` to `.env`.
2. Set `GROQ_API_KEY` in `.env` or the PowerShell environment. For first-time
   SEC acquisition, also set `SEC_USER_AGENT` to a descriptive project name
   and a real contact email, for example `FilingScope demo <you@example.com>`.
3. Run from the project root in PowerShell:

   ```powershell
   .\demo.ps1
   ```

The launcher installs the locked Python 3.12 environment, checks the Groq
credential, warms the tokenizer and pinned Nomic embedding model, and prepares
the starter filing bundle if its freeze file is missing. The first run may need
network access for package/model downloads, missing SEC sources and Groq
requests. The hosted writer has a configured process cap of $20; review the
launcher limits before starting a live session.

Open `http://127.0.0.1:8765`. Confirm the workspace name and document count in
the header, then try one lookup, one calculation, one narrative question and
one unsupported-period question. Use the EN/VI selector to switch response
language. Citation links open the pinned local PDF at the physical source page.

## Normal session and restart

- Keep the PowerShell window open while using the UI. Press `Ctrl+C` there to
  stop the server.
- Rerun `.\demo.ps1` for a warm restart. The launcher validates the frozen
  bundle and uses the local model cache; Groq still needs network access for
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

## Bundle recovery

The current launcher selects `data/acceptance-2026-v2` and does not accept a
bundle-path parameter. Do not edit frozen PDFs, indexes or manifests in place.
If a hash mismatch or missing-file error appears, stop the server and restore
the exact bundle, or build and validate a fresh versioned bundle. To run a
non-default, hash-verified bundle, start `scripts.run_local_research` directly
after the pinned Nomic model is cached:

```powershell
$BundlePath = 'data/my-validated-bundle'
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
uv run --locked python -m scripts.run_local_research --bundle $BundlePath --retrieval-policy statement --provider-run --max-provider-calls 500 --max-provider-input-tokens 20000000 --max-provider-output-tokens 2000000 --max-provider-cost-usd 20 --max-provider-evidence-tokens 4096
```

PFGC FY2026 is reserved for independent final acceptance. Do not point the
demo at PFGC for answering, prediction or scoring until an independent reviewer
has signed the exposure review and frozen the questions, gold and rubric.

## Common startup errors

| Message or symptom | Operator action |
|---|---|
| `Install uv ...` | Install `uv`, reopen PowerShell and run `.\demo.ps1` again. |
| `Set GROQ_API_KEY ...` | Add a valid key to `.env` or the environment, then restart. Do not paste the key into the chat or commit `.env`. |
| `SEC_USER_AGENT must include ... real contact email` | Configure `SEC_USER_AGENT` with the project name and a contact email, then rerun acquisition. |
| Model download or tokenizer cache failure | Allow network access for first-time setup and rerun the launcher. Check that global offline variables are not preventing model download during setup. |
| `A source PDF differs from the filing corpus` or a PDF endpoint HTTP 409 | Stop the server and restore the pinned bundle. Do not replace only the PDF or index file. |
| HTTP 409 from `/api/research` | Another request is active. Wait and retry. |
| Terminal research error or Groq timeout | Check provider connectivity and the server console; retry after the active request ends. |

## Release checks still open

The current Windows worktree has passed local API and regression checks, but a
clean-host installation, warm restart on that host, interrupted bundle update
and restore, and browser-driven four-flow rehearsal are still outstanding.
Record the host, bundle and code fingerprints, route latency and provider usage
when closing those checks. See the [implementation progress](IMPLEMENTATION_PROGRESS.md)
for receipts and current acceptance gates.
