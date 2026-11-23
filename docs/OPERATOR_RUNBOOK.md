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
the internal PG/Cisco source bundle if its freeze file is missing. It copies
only label-free runtime files into an immutable generation under
`.local/filingscope/generations/`, validates the full runtime offline, then
atomically publishes `.local/filingscope/active.json`. The first run may need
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

The UI accepts only the exact, label-free PG/Cisco FY2026 runtime inventory.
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
