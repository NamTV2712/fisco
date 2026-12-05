# FiSco Roadmap Clean-Checkout & Milestone Replay Guide

This guide documents how to reconstruct the local benchmark inputs on a fresh checkout and run the unified milestone replay (`scripts/run_milestone_replay.py`) for SEC FinanceBench Dev (60 cases) and Vietnam Dev24 (24 cases).

## Split exposure & sealed evaluation sets

- **Development-exposed (used for M0–M6):**
  - SEC FinanceBench `development` split (`60` questions, SHA-256 `6301a053ededa2ce62574cb04ed0c208f51576c9e3191fb15a056c7d17795ca3`).
  - Vietnam `dev_regression` (9 issuers: `FPT, HPG, VNM, MWG, PNJ, VCB, TCB, SSI, VCI`), `vn_filing_evidence_dev24.json` (`FPT, VCB, MWG`), and the 6 **previously opened VN validation issuers (`MSN, GAS, DGC, MBB, BID, HCM`)**, explicitly recorded as `development_exposed_previously_opened` in [`docs/VN_EVAL_SPLIT_MANIFEST.json`](VN_EVAL_SPLIT_MANIFEST.json).
- **Sealed / untouched during M0–M6:**
  - FinanceBench `validation` (45) and `held_out` (45) splits.
  - `PFGC` (Performance Food Group).
  - Six sealed Vietnam test issuers (`SAB, REE, FRT, CTG, VPB, VND`).

## 1. Clean-checkout environment setup

```powershell
uv sync --locked --python 3.12
.venv\Scripts\Activate.ps1
python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
```

## 2. Reconstruct SEC FinanceBench benchmark inputs (no `.local/` receipt required)

`src/evaluation/filing_dev.py` reconstructs the exact 60-case FinanceBench `development` split deterministically from `data/financebench/source/financebench_open_source.jsonl` using `build_company_splits` (`SPLIT_SEED = "filingscope-financebench-company-split-v1"`) and verifies `DEV_QUESTIONS_DIGEST`.

1. Download the pinned FinanceBench dataset and referenced 84 PDFs:
   ```powershell
   python -m scripts.download_financebench
   ```
2. Build the frozen P1 PDF page cache (`data/financebench/cache/extracted_pages_d5c2a1369d9997a3055a.jsonl`) and P1 embedding/index artifacts (`data/financebench/runs/3ea92c895826e46ccf03ee52248771cc83e779e90b1660c390d29f2c4abfd18f/`):
   ```powershell
   python -m scripts.run_financebench_retrieval
   ```
   This also caches `nomic-ai/nomic-embed-text-v1.5` at pinned revision `e9b6763023c676ca8431644204f50c2b100d9aab`.

## 3. Reconstruct Vietnam benchmark inputs

1. Fetch and SHA-256 verify the official Vietnam PDFs listed in `docs/examples/vn_pilot_sources.csv` and `tests/fixtures/vn_filing_evidence_dev24.json` into `.local/vn-pilot/raw/`:
   - Follow [`docs/VN_MARKET_PILOT_PLAN.md`](VN_MARKET_PILOT_PLAN.md) or run the cache loader `VnPilotCache` against the official IR URLs; every PDF is verified against its locked 64-hex SHA-256 before activation.
2. Pre-cache the multilingual embedding model (`intfloat/multilingual-e5-small`) in the local HuggingFace cache, and prepare persisted PaddleOCR pages (optional extra `--extra vn-ocr`) for scanned PDF diagnostics.

## 4. Verify inputs and run a milestone replay

Check all question, PDF, index, model, and grader hashes without running inference (missing or mismatched inputs are reported by exact name):

```powershell
python -m scripts.run_milestone_replay --milestone M0 --market all --out .local/milestones/m0-baseline --check-inputs-only
```

Run the full cold / warm / reversed-order (`ties`) serving replay into a dedicated run directory and emit a compact tracked scorecard:

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:PYTHONUTF8 = '1'
python -m scripts.run_milestone_replay `
    --milestone M0 `
    --market all `
    --out .local/milestones/m0-baseline `
    --write-scorecard docs/scorecards/m0_baseline.json
```

Each milestone writes raw per-case receipts to its dedicated `.local/milestones/<milestone>/` directory (git-ignored) and commits only the compact scorecard under `docs/scorecards/`.

## 5. Local CI parity checks (same as `.github/workflows/backend.yml`)

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:PYTHONUTF8 = '1'
python -m scripts.check_tracked_secrets
python -m compileall -q configs scripts src tests
ruff check configs scripts src tests
mypy
python -m scripts.run_offline_checks
```
