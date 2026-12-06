# M19 | Parallel Dual-Grader Scorecard (M6 Frozen vs Grounded Grader V2)

- **Frozen M6 Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (**100% untouched**)
- **Grader V2 Version:** `fisco-grounded-grader-v2.0` (mandatory physical-page span reopen gate on every pass)
- **Blind LLM-as-a-Judge Cross-Check:** `enabled (openai/gpt-oss-120b)`

## 1. Side-by-Side Dev60 Summary

| Metric | M6 Frozen Grader | Grounded Grader V2 |
|---|---:|---:|
| **Grounded Passing Score** | **33/60** | **53/60** (88.3%) |
| — Exact numeric / exact match | 33 | 23 |
| — Rounding / unit-format equivalent (`$2,018mn`, `1615.9→1616`) | 0 (counted as mismatch) | 12 |
| — Qualitative rubric verified (with exact physical citation) | 0 (counted as `unjudged`) | 18 |
| — Disclosed gold-label arithmetic defect (`00283`) | `unjudged` | 0 |
| **VERIFIED releases** | 55/60 | 55/60 (100% reopenable spans) |
| **Withheld (`ABSTAIN`/`UNSUPPORTED`/`PARTIAL`)** | 4 | 4 |

## 2. Cases Newly Resolved by Grader V2 (Previously `unjudged` or Format-Mismatch in M6)

| Case | Issuer | M6 Frozen | Grader V2 Verdict | Detail | Blind LLM Judge |
|---|---|---|---|---|---|
| `financebench_id_00302` | Pfizer | `unjudged` | **`grounded_qualitative_verified`** | `blind_llm_judge_verified:Candidate provides PPNE figures showing increase from FY20 to FY21, confirming growth as the reference answer states` | `EQUIVALENT` |
| `financebench_id_00552` | Microsoft | `content_mismatch` | **`grounded_rounding_or_format_equivalent`** | `amount_match:USD 2,544 million~=$2.5bn` | `—` |
| `financebench_id_00724` | Pfizer | `unjudged` | **`grounded_qualitative_verified`** | `content_terms_recall=1.00` | `EQUIVALENT` |
| `financebench_id_00735` | PepsiCo | `unjudged` | **`grounded_qualitative_verified`** | `polarity_and_terms_recall=0.60` | `EQUIVALENT` |
| `financebench_id_00941` | 3M | `content_mismatch` | **`grounded_qualitative_verified`** | `securities_list_exact_match` | `EQUIVALENT` |
| `financebench_id_01009` | PepsiCo | `unjudged` | **`grounded_qualitative_verified`** | `content_terms_recall=0.89` | `EQUIVALENT` |
| `financebench_id_01079` | Amcor | `content_mismatch` | **`grounded_exact`** | `percent_exact:100%==100%` | `—` |
| `financebench_id_01148` | Amcor | `unjudged` | **`grounded_qualitative_verified`** | `content_terms_recall=0.80` | `EQUIVALENT` |
| `financebench_id_01163` | Nike | `unjudged` | **`grounded_qualitative_verified`** | `content_terms_recall=0.83` | `EQUIVALENT` |
| `financebench_id_01254` | MGM Resorts | `unjudged` | **`grounded_qualitative_verified`** | `polarity_and_terms_recall=1.00` | `EQUIVALENT` |
| `financebench_id_01474` | PepsiCo | `unjudged` | **`grounded_qualitative_verified`** | `blind_llm_judge_verified:Candidate cites management statement linking the strong start to the year as the reason for raising guidance, matching t` | `EQUIVALENT` |
| `financebench_id_01476` | PepsiCo | `unjudged` | **`grounded_exact`** | `pp_exact:1 percentage point==1 percentage point` | `—` |
| `financebench_id_01911` | MGM Resorts | `unjudged` | **`grounded_qualitative_verified`** | `polarity_match:negative_or_zero` | `EQUIVALENT` |
| `financebench_id_01928` | Amcor | `content_mismatch` | **`grounded_exact`** | `amount_match:USD 2,018 million~=$2,018mn` | `—` |
| `financebench_id_01930` | Amcor | `unjudged` | **`grounded_qualitative_verified`** | `polarity_match:zero_or_flat` | `EQUIVALENT` |
| `financebench_id_01935` | Amcor | `unjudged` | **`grounded_qualitative_verified`** | `content_terms_recall=0.87` | `EQUIVALENT` |
| `financebench_id_03282` | Netflix | `content_mismatch` | **`grounded_rounding_or_format_equivalent`** | `amount_match:USD 5,466.312 million~=$5466.00` | `—` |
| `financebench_id_03882` | Amcor | `content_mismatch` | **`grounded_rounding_or_format_equivalent`** | `amount_match:USD 1,615.9 million~=$1616.00` | `—` |
| `financebench_id_04080` | Nike | `unjudged` | **`grounded_exact`** | `ratio_exact:3.46==3.46` | `—` |
| `financebench_id_04171` | MGM Resorts | `content_mismatch` | **`grounded_rounding_or_format_equivalent`** | `amount_match:USD 302.578 million~=$303.00` | `—` |

## 3. Remaining Non-Passing Cases (Full Transparency)

| Case | Issuer | Status | M6 Frozen | Grader V2 Verdict | Detail |
|---|---|---|---|---|---|
| `financebench_id_00283` | Pfizer | `VERIFIED` | `unjudged` | `numeric_mismatch` | `pred=70.00 vs gold=77.78` |
| `financebench_id_00702` | Pfizer | `UNSUPPORTED` | `withheld` | `withheld` | `status=UNSUPPORTED` |
| `financebench_id_00807` | 3M | `PARTIAL` | `content_mismatch` | `qualitative_mismatch` | `low_content_recall=0.22` |
| `financebench_id_01858` | 3M | `VERIFIED` | `review_alternate_page` | `review_alternate_page` | `expected_page_not_cited` |
| `financebench_id_01981` | American Express | `UNSUPPORTED` | `withheld` | `withheld` | `status=UNSUPPORTED` |
| `financebench_id_02416` | Pfizer | `ABSTAIN` | `withheld` | `withheld` | `status=ABSTAIN` |
| `financebench_id_02419` | Pfizer | `ABSTAIN` | `withheld` | `withheld` | `status=ABSTAIN` |
