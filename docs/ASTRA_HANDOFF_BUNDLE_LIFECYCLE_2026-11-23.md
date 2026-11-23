# Astra handoff — release bundle lifecycle decision

Date: 2026-11-23
Branch: `main`
Decision: Astra selected atomic active-pointer promotion and rollback. Implementation and the clean-host rehearsal are tracked below.

## Astra resolution — 2026-11-23

The lifecycle decision is resolved and implemented. The supported UI starts
from `.local/filingscope/active.json`, resolves one generation at startup, and
does not hot-swap a running process. The starter allowlist is the exact,
label-free PG/Cisco FY2026 inventory. PFGC stays outside the UI even if its
directory is renamed; reviewer approval only authorizes its separate,
one-time final benchmark run.

Each generation is immutable and identified by both the corpus and runtime
payload fingerprints, so re-indexing unchanged filings can still create a new
generation. Promotion validates the candidate with the offline
`load_filing_runtime` path, then atomically replaces a same-volume pointer
containing current and previous hash-bound records. Cross-process publishers
and rollback are serialized. Rollback revalidates the previous generation
before swapping the pointer. The server must be restarted to use a promoted or
restored generation.

Implementation is in `src/runtime/demo_bundle.py`,
`scripts/prepare_demo_bundle.py`, `scripts/rollback_demo_bundle.py`,
`scripts/run_local_research.py`, and `demo.ps1`. Unit tests cover allowlisting,
payload drift, hash/path validation, interrupted pointer replacement,
concurrent promotion, QA stripping and rollback. The remaining lifecycle gate
is the clean-host Windows and browser rehearsal, not the architecture choice.

## Product and cohort constraints

- Continue the D8 RAG runtime, with PageIndex removed. Keep `statement` as the
  release retrieval policy and Groq `openai/gpt-oss-120b` for eligible writing
  and translation. Do not use local Qwen.
- Ship a single-user loopback Windows demo by 2026-12-20. The current starter
  is an internal PG/Cisco regression workspace.
- AutoZone FY2026 is development. Performance Food Group FY2026 (PFGC) is the
  final cohort. Do not predict or score PFGC until an independent reviewer
  verifies exposure and freezes 10 bilingual intents, gold and rubric.
- The user asked that completed slices be committed to `main`.

## Work completed and evidence

Recent commits on `main`:

- `d459e75 fix: score year-over-year growth calculations`
- `747204f test: verify recovery after client disconnect`
- `170db7f docs: add Windows demo operator runbook`

The AutoZone r5 prediction receipt is
`.local/release-20261220/regression/auto-zone-development-groq120b-2026-11-23-r5.jsonl`
(SHA-256 `2295153f358cd6a80cf330f29b57b7313435cfa4691fc3cac7c2d61de66fb9f6`).
Corrected scoring reports 10/10 typed numeric values, 10/10 strict numeric
claims with page citations, 4/4 calculations, 14/14 cited pages and 6/6
negative dispositions. Legacy all-number exact is 6/10. Four narrative claims
remain unjudged pending blinded review. These are provisional development
labels, not independent acceptance. Score receipt SHA-256:
`0598d1e094c4a18e9db39dbc8fc56ed2ec5c919609b3115609614ab293daee38`.

The scorer fix was covered by regression tests. The progress-disconnect test
confirms the request slot is released and a later request succeeds. Latest
full suite: 708 passed, 6 skipped; Ruff and configured mypy passed. Offline
disposition and claim-status accuracy are both 1.0.

The label-free PFGC runtime index already exists at
`.local/release-20261220/acceptance/pfgc-final-indexed-v1`. Its source-manifest
hash matches the staged source receipt
(`sha256:b52ab2926d31d6b83d6895b4a1ce277b97db9ce6fdc26097ce3a63149557a920`),
and a load-only smoke passed. Runtime receipts state no QA questions or labels
are included. No PFGC prediction or score exists; none was run in this turn.

## Bundle-lifecycle evidence

- `demo.ps1` pins `$BundlePath` to `data/acceptance-2026-v2`. It has no
  versioned-bundle selector or active-pointer read.
- `scripts/run_local_research.py` accepts `--bundle`, and the runtime loader
  verifies the corpus, index, vectors, page cache, PDFs and SEC snapshot before
  serving. Manual startup can therefore use an alternate immutable bundle.
- `scripts/prepare_release_acceptance.py::prepare_release_cohort` requires a
  fresh output directory and writes source files, Company Facts and index into
  it. A failed build leaves a partial directory; a retry to that same path is
  rejected. Building into a new path preserves the current bundle, but there
  is no atomic activation pointer or rollback command.
- The local UI server is single-request and loopback-only. T6 now covers typed
  runtime timeout errors, disconnect recovery, 409 busy responses and a 30
  request sequential smoke. `docs/OPERATOR_RUNBOOK.md` documents current
  startup and recovery behavior.
- Clean-host installation, interruption during bundle publication, restore,
  and a browser-driven four-flow release rehearsal remain open.

## Historical recommendation before Astra's resolution

For the December single-user demo, the lowest-risk path is to keep immutable
versioned bundle directories and select a validated bundle explicitly at
startup; avoid adding a pointer until an update workflow needs in-place
promotion. If the atomic-pointer requirement remains mandatory, add a small
same-volume JSON pointer that is replaced only after full bundle validation,
and test that interruption before replacement leaves the previous pointer and
bundle usable. Do not add live file swapping while the server is running.

Before implementing a pointer, decide:

1. Is `demo.ps1` to keep the exposed PG/Cisco regression starter, or should the
   launcher move to a clean label-free demo bundle?
2. If a pointer is added, what signed review receipt authorizes promotion of
   the PFGC `final` cohort? The current exposure receipt is explicitly a draft.
3. Is promotion only allowed after stopping the one-user server, with rollback
   performed by restoring the prior pointer on the next launch?

The independent reviewer gate for PFGC remains external and must not be
replaced by a code-side assumption. Do not run a final prediction or scorer
until the reviewer freeze is available.
