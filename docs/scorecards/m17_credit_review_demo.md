# M17 | Auditable Two-Period Credit-Review Workflow & Live-Formula Excel Demo

## 1. Two Replayable Demo Cases (VN HOSE & US SEC)

| Market | Issuer | Periods | Review Date | Verified Rows | Reopened Zero-Drift | Live-Formula Workbook |
|---|---|---|---|---:|---|---|
| `VN_HOSE` | **MSN** | FY2023 → FY2024 | `2025-05-01` | **3/3** | `True` | `docs/examples/vn_msn_credit_review_memo.xlsx` |
| `US_SEC` | **PepsiCo** | FY2021 → FY2022 (+ May 2023 8-K) | `2023-06-01` | **3/3** | `True` | `docs/examples/us_sec_credit_review_memo.xlsx` |

### Point-in-Time Cutoff Audit Demo (VN MSN)

- **At review date `2025-05-01`** (after MSN Annual Report 2024 publication on `2025-04-25`): **3/3 `VERIFIED`** (`evidence_fingerprint=sha256:9a7abd9dfe1f36e5...`).
- **At review date `2025-04-01`** (after audited FS `2025-03-03`, before Annual Report `2025-04-25`): statuses degrade cleanly to **`['PARTIAL', 'PARTIAL', 'PARTIAL']`** (numeric audited cells stay verified while unavailable management explanations appear in `Unresolved Questions`), and `verify_reopened_memo` catches drift immediately (`cutoff_drift_detected=True`).

## 2. Three-Minute Live Walkthrough

1. **Run & Inspect (`0:00–1:00`):** Run `python -m scripts.run_m17_credit_review_demo` to generate both memos from local SHA-256 verified filings (`0` LLM calls).
2. **Open Live-Formula Workbooks (`1:00–2:00`):** Open `docs/examples/vn_msn_credit_review_memo.xlsx` and `docs/examples/us_sec_credit_review_memo.xlsx`. Inspect Sheet 1 (`Credit_Review_Memo`: live `=D11-C11` and `=IF(C11=0,0,(D11-C11)/ABS(C11))` formulas), Sheet 2 (`Evidence_Audit_Trail`: exact page, cell/span coordinates, SHA-256, official URL), and Sheet 3 (`Reviewer_Signoff`: `=IF(B5=Credit_Review_Memo!B7,"MATCH","DRIFT_DETECTED")`).
3. **Reopen & Verify Cutoff Integrity (`2:00–3:00`):** Re-run at `2025-05-01` → `MATCH`; shift review date to `2025-04-01` → `VERIFIED → PARTIAL` transition + fingerprint drift flag.

## 3. Analyst Productivity Study

- **Measured practitioner time saved:** **`unmeasured`** (`practitioner_runs_completed=0`; target `>=30%` median reduction vs manual PDF+Excel under the counterbalanced 4-analyst protocol defined in `src/runtime/credit_review_memo.py`).
