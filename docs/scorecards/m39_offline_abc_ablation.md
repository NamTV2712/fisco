# M39 Commit 4 — Offline A/B/C Replay & Ablation Matrix (`$0.00`, `hosted_calls = 0`)

- **Git SHA:** `94f4b973393a6253a762a1af325d36eeb7487829` (Historical Baseline: `da043920e1ebf75e885105844d7576c6002ac46a`)
- **Hosted LLM Calls:** **`0`** | **Inference Spend:** **`$0.00`** | **Sealed Splits:** `100%_CLOSED_UNOPENED`
- **Promotion Gate Verdict:** **`INCONCLUSIVE_INSUFFICIENT_BOTH_ISSUER_OFFLINE_REPLAY_GAIN`** (`passed=False`; `net_accuracy_gain=+2`, `DVN=+2`, `EOG=+0`, `both_issuers_improved=False`, `zero_regressions=True`). Safety/Ledger fixes close independently: **`True`**.

## 1. Headline A/B/C Results (Accuracy Gain & Safety Risk Reduction Strictly Separated)

| Metric | Value | Evidence Class / Notes |
|---|---:|---|
| **FinRank Replay Coverage (`N/130`)** | **`47/130`** (`Quant 18/43`, `Qual 29/87`) | `offline_replay` + `offline_product_run` (`83` labeled `requires_live_inference` with blank candidate accuracy) |
| **Config A — Baseline Quant (`score_final_conclusion_numeric`)** | `11/43` | `archived_prediction` (M30 predictions) |
| **Config C — Quant Accuracy on Replayable (`x/N`)** | **`13/18`** | `offline_replay` + `offline_product_run` |
| **Genuine Accuracy Gain (`wrong/missing → accurate`, A→C)** | **`+2`** (`DVN +2`, `EOG +0`) | **Accuracy column ONLY** (excludes `VERIFIED → PARTIAL` downgrades) |
| **Regressions (`accurate → wrong`, A→C)** | **`0`** | Zero regression check on passing controls |
| **Safety Risk Reduction (Config B — wrong M30 downgraded)** | **`3`** | **Separate safety column** (NOT counted as accuracy gain) |
| **Safety Risk Reduction (Config B — M37 / `da04392` smoke false `VERIFIED` caught)** | **`1`** (`b06c4f9b`) | **Separate safety column** (reconstructed directly from rows) |
| **Config B False-Block Rate on Passing Controls** | **`0`** | Zero valid answers falsely blocked |
| **FinanceBench Dev60 Frozen M6 Strict Replay** | **`33/60`** (`drift=0`, grader `dd429c0f1d77c109...`) | `offline_replay` (measured M32 V2 Det `54/60`, Judge `55/60`; `55/56/57` remain projected) |

## 2. Per-Issuer Breakdown (DVN vs EOG)

| Issuer | Replayable Scored | `requires_live_inference` | Retained Accurate | Wrong → Right (`+Acc`) | Right → Wrong | Safety Downgraded (M30) | Safety Caught (M37/Smoke) | False Blocks |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **DVN** | 26 | 34 | 23 | **+2** | 0 | 0 | 0 | 0 |
| **EOG** | 21 | 49 | 17 | **+0** | 0 | 3 | 1 | 0 |

## 3. Concrete Cases Genuinely Rescued Offline (`A: wrong/missing → C: accurate grounded`)

| Prefix | Ticker | Family | Config A | Config C (`VERIFIED` Answer Preview) |
|---|---|---|---|---|
| `d8ed3c3c` | DVN | `F3_interest_coverage` | `PARTIAL` (`acc=False`) | Devon Energy Corporation interest coverage (using gross interest expense) is 19.30x (7739 / 401). [Source 1] [Source 2] EBITDAX (FY2024) was $7739 million. [Source 1] gross interes |
| `ed6327fe` | DVN | `F4_period_yoy_stepwise` | `PARTIAL` (`acc=False`) | Devon Energy Corporation Oil, gas and NGL sales YoY changes were: -23.37% from FY2022 to FY2023, then +3.57% from FY2023 to FY2024. [Source 1] [Source 2] [Source 3] Oil, gas and NG |

## 4. Complete 130-Row FinRank Matrix (`43` Quant + `87` Qual)

| # | Prefix | Ticker | Type | DispGold | A (`status`/`acc`) | B (`status`/`down`/`smoke_caught`) | C (`status`/`acc`/`mode`) | Transition |
|---:|---|---|---|---|---|---|---|---|
| 1 | `019a569f` | DVN | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 2 | `01f57c47` | EOG | Quan | 0 | `UNSUPPORTED`/`False` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 3 | `04956d7f` | EOG | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 4 | `0592af0d` | DVN | Quan | 1 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 5 | `08af2b1e` | DVN | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 6 | `0a5d18e3` | EOG | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 7 | `0d3aef57` | EOG | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 8 | `0dab2855` | DVN | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 9 | `104d090c` | DVN | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 10 | `15ed098e` | EOG | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 11 | `178877d1` | EOG | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 12 | `18f9f097` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 13 | `1a73ed74` | EOG | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 14 | `1d6bc52d` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 15 | `204460dd` | DVN | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 16 | `22a0e4b3` | DVN | Quan | 0 | `ABSTAIN`/`False` | `ABSTAIN`/`0`/`0` | `ABSTAIN`/``/`requires_live_inference` | `requires_live_inference` |
| 17 | `234d1231` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 18 | `235e543d` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 19 | `24c14bb1` | EOG | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 20 | `24cb1575` | EOG | Quan | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 21 | `26dec69d` | EOG | Quan | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 22 | `2bfa940c` | EOG | Quan | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 23 | `2c541547` | DVN | Qual | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |
| 24 | `2d4882f0` | DVN | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 25 | `32195974` | EOG | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 26 | `33245650` | DVN | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 27 | `33b68bf1` | EOG | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 28 | `35fbcfbb` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 29 | `38a06a33` | DVN | Quan | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 30 | `3a94cf5f` | EOG | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 31 | `3abdd44a` | DVN | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 32 | `3abf26a4` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 33 | `3d6baa2d` | DVN | Qual | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |
| 34 | `3dda209f` | EOG | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 35 | `3e74354b` | DVN | Qual | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |
| 36 | `4725143c` | EOG | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 37 | `48a8e12c` | DVN | Qual | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |
| 38 | `4a5f22e4` | DVN | Quan | 1 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 39 | `4f6ba710` | DVN | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 40 | `509d0ddf` | EOG | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference_or_human_judge` | `requires_live_inference` |
| 41 | `51a4d400` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 42 | `51f7646b` | EOG | Quan | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |
| 43 | `56d0c36f` | EOG | Quan | 0 | `UNSUPPORTED`/`False` | `UNSUPPORTED`/`0`/`0` | `PARTIAL`/`False`/`offline_product_run_partial` | `still_inaccurate_or_partial` |
| 44 | `57a1657a` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 45 | `589108d3` | EOG | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `VERIFIED`/`False`/`offline_product_run_recovered` | `still_inaccurate_or_partial` |
| 46 | `58cd81c4` | EOG | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 47 | `58e65e3c` | EOG | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 48 | `58f208c8` | DVN | Quan | 1 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 49 | `59761303` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 50 | `5f5369bb` | DVN | Quan | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 51 | `6011ed76` | DVN | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 52 | `6177332c` | EOG | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 53 | `621a8056` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 54 | `624809fa` | EOG | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 55 | `6375acfe` | EOG | Quan | 0 | `UNSUPPORTED`/`False` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 56 | `63ec8b0b` | EOG | Qual | 1 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 57 | `64cd491b` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 58 | `661f09eb` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 59 | `686e1978` | DVN | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 60 | `68f34795` | EOG | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 61 | `6a06d4cf` | EOG | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 62 | `6ce2fffa` | EOG | Quan | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/`False`/`offline_product_run_recovered` | `still_inaccurate_or_partial` |
| 63 | `6ecda9ee` | DVN | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 64 | `709826cd` | DVN | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 65 | `718beaca` | DVN | Quan | 1 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 66 | `725f0289` | EOG | Quan | 1 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 67 | `7348b1d4` | DVN | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `VERIFIED`/`False`/`offline_product_run_recovered` | `still_inaccurate_or_partial` |
| 68 | `74e534a9` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 69 | `7670ba0d` | DVN | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 70 | `7c3f9fe3` | DVN | Qual | 0 | `ABSTAIN`/`` | `ABSTAIN`/`0`/`0` | `ABSTAIN`/``/`requires_live_inference` | `requires_live_inference` |
| 71 | `7c602d33` | EOG | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 72 | `7cb1ceab` | EOG | Qual | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |
| 73 | `7e41b20c` | DVN | Quan | 1 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 74 | `7e65f079` | EOG | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 75 | `7eca3d02` | DVN | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 76 | `7fab3a99` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 77 | `80133c65` | EOG | Quan | 0 | `UNSUPPORTED`/`False` | `UNSUPPORTED`/`0`/`0` | `VERIFIED`/`False`/`offline_product_run_recovered` | `still_inaccurate_or_partial` |
| 78 | `84e6535a` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 79 | `8579366f` | EOG | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 80 | `8833c214` | DVN | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 81 | `8a0403db` | EOG | Qual | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |
| 82 | `8b664bcf` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 83 | `8f72c5d7` | DVN | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 84 | `8fa14efd` | EOG | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 85 | `9311a317` | DVN | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 86 | `95180d57` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 87 | `9888e2db` | EOG | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 88 | `9c6db9fa` | EOG | Qual | 0 | `VERIFIED`/`False` | `PARTIAL`/`1`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 89 | `9f6f8650` | EOG | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 90 | `a06cdf55` | EOG | Quan | 0 | `UNSUPPORTED`/`False` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 91 | `a0a29de2` | DVN | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 92 | `a0c0d2e5` | DVN | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 93 | `a384a1b4` | EOG | Quan | 0 | `UNSUPPORTED`/`False` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 94 | `a433d145` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 95 | `a480e3e4` | DVN | Quan | 1 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 96 | `a644be9e` | EOG | Qual | 0 | `ABSTAIN`/`` | `ABSTAIN`/`0`/`0` | `ABSTAIN`/``/`requires_live_inference` | `requires_live_inference` |
| 97 | `abd1ac97` | DVN | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 98 | `acd15059` | EOG | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 99 | `aed443e4` | DVN | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 100 | `aed47b01` | EOG | Quan | 0 | `UNSUPPORTED`/`False` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 101 | `af94c1e1` | EOG | Quan | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 102 | `b06c4f9b` | EOG | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`1` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 103 | `b3eb1890` | EOG | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 104 | `b446d1c7` | EOG | Qual | 0 | `ABSTAIN`/`` | `ABSTAIN`/`0`/`0` | `ABSTAIN`/``/`requires_live_inference` | `requires_live_inference` |
| 105 | `b6ca8819` | DVN | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 106 | `b6f32b40` | EOG | Qual | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |
| 107 | `b918bdf1` | DVN | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 108 | `bb84965f` | DVN | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 109 | `bd967ae2` | DVN | Quan | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 110 | `ca499ace` | EOG | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 111 | `d15bee40` | EOG | Quan | 0 | `UNSUPPORTED`/`False` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 112 | `d448453a` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 113 | `d8ed3c3c` | DVN | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `VERIFIED`/`True`/`offline_product_run_recovered` | `wrong_or_missing_to_accurate` |
| 114 | `daa07a83` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 115 | `dbfa4803` | EOG | Qual | 0 | `VERIFIED`/`False` | `PARTIAL`/`1`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 116 | `ddb37d75` | DVN | Qual | 0 | `VERIFIED`/`True` | `VERIFIED`/`0`/`0` | `VERIFIED`/`True`/`offline_replay_retained` | `retained_accurate` |
| 117 | `e45d9817` | EOG | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 118 | `e5b24e94` | DVN | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference` | `requires_live_inference` |
| 119 | `e6e2830d` | EOG | Qual | 0 | `VERIFIED`/`False` | `VERIFIED`/`0`/`0` | `VERIFIED`/``/`requires_live_inference_or_human_judge` | `requires_live_inference` |
| 120 | `e9fb4fb2` | DVN | Qual | 0 | `UNSUPPORTED`/`` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 121 | `ea31469c` | DVN | Qual | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |
| 122 | `ed565d63` | DVN | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 123 | `ed6327fe` | DVN | Quan | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `VERIFIED`/`True`/`offline_product_run_recovered` | `wrong_or_missing_to_accurate` |
| 124 | `efe6e425` | EOG | Qual | 0 | `VERIFIED`/`False` | `PARTIAL`/`1`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 125 | `f1e86e68` | DVN | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 126 | `f42f0b62` | EOG | Qual | 0 | `ABSTAIN`/`` | `ABSTAIN`/`0`/`0` | `ABSTAIN`/``/`requires_live_inference` | `requires_live_inference` |
| 127 | `f76b41be` | EOG | Qual | 0 | `PARTIAL`/`False` | `PARTIAL`/`0`/`0` | `PARTIAL`/``/`requires_live_inference` | `requires_live_inference` |
| 128 | `f8c330e7` | EOG | Qual | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |
| 129 | `f8d16e47` | EOG | Quan | 0 | `UNSUPPORTED`/`False` | `UNSUPPORTED`/`0`/`0` | `UNSUPPORTED`/``/`requires_live_inference` | `requires_live_inference` |
| 130 | `f9df841a` | DVN | Quan | 0 | `PARTIAL`/`True` | `PARTIAL`/`0`/`0` | `PARTIAL`/`True`/`offline_replay_retained` | `retained_accurate` |

## 5. Reproduction Command (`$0.00`)

```powershell
python -m scripts.run_m39_offline_abc_replay
```
