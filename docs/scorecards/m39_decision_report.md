# M39 — Báo Cáo Quyết Định Cuối (Pha Cứng Hóa Offline `$0.00`)

- **Điểm dừng:** Hoàn tất báo cáo quyết định offline `$0.00` (chưa thực hiện các lời gọi trả phí như full run `$1.50`, paid smoke, Groq generation, critic `20B` hay Official RAGAS có API; các hạng mục này thuộc pha đánh giá tiếp theo khi được cấp ngân sách).
- **Tổng số Hosted LLM Calls trong toàn pha:** **`0`** (`hosted_calls = 0`, `inference_spend_usd = $0.00`, bảo vệ bởi `configs.offline_guard.offline_socket_guard()` + `CountingOfflineFakeLLM`).
- **Baseline lịch sử:** `da043920e1ebf75e885105844d7576c6002ac46a` (`origin/main` trước khi bắt đầu pha).
- **M6 Frozen Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (**100% nguyên vẹn**).
- **Trạng thái các tập Sealed:** **`100%_CLOSED_UNOPENED`** (FinanceBench `validation` 45, `held-out` 45, `PFGC`, VN `CTG/FRT/REE/SAB/VND/VPB`).
- **Kết quả kiểm thử offline toàn repo (`scripts.run_offline_checks`):** **`1,129 passed, 0 failed, 6 skipped`** (`disposition_accuracy = 1.0`, `claim_status_accuracy = 1.0`, `0` secret issues, `ruff` & `compileall` sạch).

---

## 1. Sửa được gì?

### Chuỗi 5 Commit trên `main` (từ mốc lịch sử `da04392`)

| Mốc | Commit SHA | Nội dung sửa trước–sau | Test / Artifact chứng minh |
|---|---|---|---|
| Baseline | `da04392` | Mốc lịch sử trước pha; khóa manifest & hash tại `.local/milestones/m39-offline-hardening/run_manifest.json` | [m39_baseline_reference_bundle.md](m39_baseline_reference_bundle.md) |
| **Commit 1** | `2f3e174` | **Hòa giải báo cáo & khóa baseline so sánh được:** sinh headline & gate M37 trực tiếp từ `m37_ablations.json` (`0/11 → 1/11`, `EOG` only, `promotion_gate_passed: false`), tách riêng cột đánh giá thủ công `+7`; xuất retrieval đủ 130 dòng (68 union, 124 aligned, 6 unaligned); đính chính `README.md` & `m38_pilot_candidate_handoff.md` (onboarding 6 issuer = diễn tập fixture, M39 = `unmeasured`, Dev60 `55/56/57` = dự kiến, tách rõ `0/43` vs `11/43` là 2 scorer trên cùng M30 predictions). | `tests/test_m39_commit1_baseline_reconciliation.py` (`4/4` PASS); [m37_ablations.md](m37_ablations.md); [m39_baseline_retrieval.md](m39_baseline_retrieval.md) |
| **Commit 2** | `da28973` | **Sửa Evidence Ledger & điều kiện cấp `VERIFIED`:** bỏ đường dùng chung span anchor, bỏ cắt `[:4]` operand, bỏ bịa `[result, "1"]`, bỏ kỳ mặc định `"FY"`. Lưu `CalculationInputTerm` cho từng toán hạng (real `evidence_id`, `document_hash`, `page`, `page_text_span`, `metric`, `issuer`, `fiscal_period`, `scope`, `unit`, `sign`, `value`), tách `formula_constant` & `user_question_input` (`evidence_id=None`), ghi bước trung gian với `depends_on_calculation_ids` & `step_traces`. Thêm `src/verification/conclusion_verifier.py` kiểm tra sau render: lật dấu, sai cột kỳ, năm không có trong nguồn (sửa bug `or True`), sai dòng/scope/proxy, nguyên nhân không được dẫn chứng trong summary, câu 2 phần thiếu 1 vế; thống nhất hợp đồng `VERIFIED`/`PARTIAL`/`ABSTAIN`/`UNSUPPORTED` (tách riêng trạng thái phê duyệt chuyên viên). | `tests/test_m39_commit2_ledger_and_verified_contract.py` (`9/9` ca đối chứng âm–dương PASS + đối chiếu Ledger ↔ Citation ↔ Excel ↔ reopen memo lịch sử); `36/36` Ledger/Reader tests PASS |
| **Commit 3** | `94f4b97` | **Thêm 1 lượt phục hồi offline (`max_passes = 1`, zero hardcoding, tuân thủ `FilingScope` gốc):** `src/runtime/offline_recovery.py` + gắn opt-in vào `SpecialistResearchGraph` phủ đủ 5 nhóm (thiếu kết quả dẫn xuất vs số tuyệt đối; giá thực hiện vs tổng doanh thu & consolidated vs U.S. trên cùng bảng; interest coverage gross vs net & CCC có/không COGS; YoY từng năm vs CAGR vs cumulative; định tính nối nguồn / rút giải thích khi bỏ mệnh đề nguyên nhân / tách `factual_refutation` vs `strict_refusal`). Sửa lỗi đọc ngày `December 31` (`31`) và lọc `%` khi tìm số lượng bảng 10-K thật. | `tests/test_m39_commit3_single_pass_recovery.py` (`6/6` tổ hợp đối chứng PASS, `0` hosted calls) |
| **Commit 4** | `1d931c2` | **Replay A/B/C offline 130 câu FinRank + Dev60 M6 replay + regression toàn hệ thống + test wiring mock hạ tầng trả phí:** chạy A/B/C trên cùng input offline (`hosted_calls = 0`), kiểm tra tách riêng `model_id` generator vs judge, `20B` shadow-only, 1 `LLMBudgetTracker` chung cho generation/judge/RAGAS/retry, và logging `invalid_verdict_count` theo dòng trong RAGAS. | [m39_offline_abc_ablation.md](m39_offline_abc_ablation.md); `tests/test_m39_paid_run_wiring_mocks.py` (`3/3` PASS); `scripts.run_offline_checks` (`1,129 passed, 0 failed`) |
| **Commit 5** | *(commit này)* | Báo cáo quyết định cuối & điểm dừng `$0.00`. | [m39_decision_report.md](m39_decision_report.md) |

### Các ca vẫn còn sai hoặc chưa xác minh được offline
- **`83/130` câu FinRank (`25/43` Quant + `58/87` Qual)** mang nhãn **`requires_live_inference`** (điểm candidate để trống) vì cần generation mới từ LLM trên tập trang đã cải thiện từ `da04392` + verifier Commit 2 + recovery Commit 3.
- **EOG Quantitative chưa cứu được thuần offline (0 ca EOG được cứu ở Config C):** các bảng 10-K của EOG cho `b06c4f9b` (avg realized price `$/boe`), `6a06d4cf` (production-to-1P), `6177332c` (RLI) và `6375acfe` (CCC không có dòng COGS riêng) dùng cấu trúc bảng nhiều cột/nhiều đơn vị (`MBoe/d` vs `MMBoe`, rollforward reserves cuối bảng) vượt quá phạm vi bộ trích bảng regex thuần offline; trong khi `b06c4f9b` đã bị Config B **chặn thành công** không cho nhận `VERIFIED` sai.
- **Nhóm định tính F5 trên 10-K dài (`e6e2830d`):** kiểm tra thực tế trên `abc_receipts.json` cho thấy regex causal thuần offline có thể bắt nhầm câu có từ `"resulting from"` ở đoạn bảo hiểm thay vì MD&A operating income — khẳng định nhóm định tính mở (`87/130`) vẫn cần semantic synthesis có kiểm chứng (LLM + verifier Commit 2), không nên ép bằng regex.

---

## 2. Điểm có tăng thật không?

Toàn bộ kết quả dưới đây trích trực tiếp từ [`docs/scorecards/m39_offline_abc_ablation.json`](m39_offline_abc_ablation.json) (`hosted_calls = 0`, tách tuyệt đối cột **Tăng Accuracy** với cột **Giảm Rủi Ro An Toàn**):

### Bảng tổng hợp A / B / C (FinRank 130 & FinanceBench Dev60)

| Cấu hình / Chỉ số | Giá trị đo được | Loại bằng chứng | Ghi chú tách cột |
|---|---:|---|---|
| **Độ phủ replay offline FinRank (`N/130`)** | **`47/130`** (`18/43` Quant, `29/87` Qual) | `offline_replay` + `offline_product_run` | `83/130` là `requires_live_inference` (để trống điểm candidate) |
| **A — Baseline M30 Quant (`score_final_conclusion_numeric`)** | `11/43` | `archived_prediction` | Không gộp với `0/43` numeric exact lịch sử |
| **B — Baseline + Verifier/Ledger Commit 2 (An toàn)** | **`3`** M30 sai bị hạ + **`1`** smoke `da04392` (`b06c4f9b`) bị chặn | `offline_replay` | **Cột an toàn riêng** — KHÔNG cộng vào accuracy |
| **B — Chặn oan ca đúng (False-block trên passing controls)** | **`0`** | `offline_replay` | `0` ca `EQUIVALENT`/đúng bị hạ oan |
| **C — B + Single-Pass Offline Recovery (Quant trên tập replayable)** | **`13/18`** (từ `11/43` → `13/43` trên mẫu đã chấm baseline) | `offline_replay` + `offline_product_run` | **Tăng Accuracy thật: `+2` câu** (`d8ed3c3c`, `ed6327fe`) |
| **C — Hồi quy (`đúng → sai`)** | **`0`** | `offline_replay` | `0` lỗi tài chính nghiêm trọng mới |
| **FinanceBench Dev60 Frozen M6 Strict (Replay)** | **`33/60`** (`drift = 0`) | `offline_replay` | M32 đo V2 Det `54/60`, Judge `55/60`; `55/56/57` vẫn là **dự kiến** |

### Bảng theo Issuer (DVN vs EOG) — FinRank 130

| Issuer | Replayable đã chấm | `requires_live_inference` | Giữ đúng (`retained`) | **Sai → Đúng (`+Accuracy`)** | **Đúng → Sai (`Regression`)** | **Sai `VERIFIED` → Hạ (An toàn M30)** | **Chặn smoke/M37 (An toàn)** | **Chặn oan (`False Block`)** |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **DVN** | 26 | 34 | 23 | **`+2`** (`d8ed3c3c`, `ed6327fe`) | `0` | `0` | `0` | `0` |
| **EOG** | 21 | 49 | 17 | **`+0`** | `0` | `3` | `1` (`b06c4f9b`) | `0` |
| **Tổng** | **47** | **83** | **40** | **`+2`** | **`0`** | **`3`** | **`1`** | **`0`** |

- **Tách verdict tự động vs reviewer:**
  - M37 tự động (`docs/scorecards/m37_ablations.json`): `0/11 → 1/11` (tăng ròng `+1`, chỉ `EOG`, `promotion_gate_passed: false`). Đánh giá thủ công `+7` nằm tách riêng ở cột manual của [m37_ablations.md](m37_ablations.md).
  - M39 Commit 4 tự động offline (`docs/scorecards/m39_offline_abc_ablation.json`): tăng ròng `+2` trên `DVN`, `+0` trên `EOG`, `both_issuers_improved: false` → **`INCONCLUSIVE_INSUFFICIENT_BOTH_ISSUER_OFFLINE_REPLAY_GAIN`** (phần sửa an toàn & Ledger vẫn **đóng thành công độc lập**).

---

## 3. Có tái kiểm được không?

Dưới đây là 3 ca cụ thể tái kiểm được trực tiếp trên filing gốc & test đường sản phẩm (`$0.00`):

1. **Ca định lượng mở được 2 nguồn khác trang & tính lại (`d8ed3c3c`, DVN — `VERIFIED`, `offline_product_run`):**
   - **Câu hỏi:** *"Interest coverage ratio (calculation with EBITDAX)?"* (Devon Energy FY2024 10-K).
   - **Nguồn 1 (`filing_operand`):** `DVN_FY2024_10K`, trang vật lý **`p.44`**, span ký tự **`(1769, 1921)`**, `EBITDAX = $7,739 million` (`FY2024`).
   - **Nguồn 2 (`filing_operand`):** `DVN_FY2024_10K`, trang vật lý **`p.75`**, span ký tự **`(732, 893)`**, `Gross interest expense = $401 million` (`FY2024`) — ưu tiên đúng lãi vay gộp thay vì `Net financing costs = $363M` (`21.32x`) ở smoke cũ.
   - **Tính lại bằng `Decimal`:** `7739 / 401 = 19.30x` → khớp tuyệt đối FinRank gold (`19.30x`), cả 2 `CalculationInputTerm` trong Ledger trỏ đúng về 2 trang riêng biệt với `evidence_id` & `pdf_sha256` thật. *(Ca định lượng thứ hai được cứu: `ed6327fe` DVN O&G sales 2022–2024 YoY từng năm `-23.37%` rồi `+3.57%`, khớp gold 100%.)*
2. **Ca định tính mở được mệnh đề quyết định (`financebench_id_01981`, American Express & `d448453a`, EOG):**
   - **Amex `01981` (`AMERICANEXPRESS_2022_10K`, 0-based `p.44` / trang in `p.45`, `1/1` reopenable):** mở đúng mệnh đề quyết định nguyên văn: *"new card acquisitions reached record levels in 2022 and Card Member retention remained high, demonstrating the impact of investments we have made in our premium value propositions."*
   - **EOG `d448453a` (`EOG_FY2024_10K`, 0-based `p.86` / trang in `p.87`):** sau khi giữ biên cột `|` trong bảng Fair Value, trích đúng duy nhất tài sản Level 3 là `"Brent Linked Gas Sales Contract"` (`$110 million`), loại bỏ hoàn toàn lỗi dịch cột Level 2 (`Natural Gas Basis Swaps`, `$1M`) từng bị ở M30.
3. **Ca `PARTIAL` đúng vì filing thiếu dữ kiện (`CCC` khi filing không tách dòng `COGS` — `test_f3_interest_coverage_three_way_and_ccc_three_way_counterfactuals` & EOG `6375acfe`):**
   - Khi filing chỉ công bố `Inventories`, `Accounts receivable`, `Accounts payable`, `Total operating revenues` và `Total operating expenses` (không có dòng `COGS`/`Cost of sales` riêng) và người dùng **không** yêu cầu dùng OpEx proxy: hệ thống từ chối cấp `VERIFIED`, trả **`PARTIAL`** hiển thị rõ 4 thành phần đã chứng minh có nguồn + dòng thiếu rõ ràng **`Missing / unverified: missing_cogs_line_item_proxy_not_requested`**. (Khi câu hỏi tường minh cho phép OpEx proxy, hệ thống mới tính kèm nhãn `"proxy"`.)

---

## 4. Chỉ số đã kiểm chứng có thể công bố

Chỉ công bố các kết quả **đã có artifact cùng phạm vi, cùng scorer, tái lập được**:

| Chỉ số đã kiểm chứng | Con số chính xác | Phạm vi & Artifact |
|---|---|---|
| Cải thiện truy hồi trang vàng FinRank (`all_gold@10`, FF2 M37) | **`20/68 → 29/68`** (`+45%` rel; EOG Exhibit hijacks `10 → 1`) | M35 68-case union, `offline_replay` ([m37_ablations.json](m37_ablations.json)) |
| Truy hồi FinRank trên baseline khóa `da04392` (tái tạo từ từng dòng) | **`37/68`** `all_gold@10` (`58/68` `any@10`) trên 68-union; **`104/124`** `any_gold@10` (`110/124` `any@16`) trên 124 ca aligned | FinRank DVN+EOG FY2024, `offline_replay` ([m39_baseline_retrieval.json](m39_baseline_retrieval.json)) |
| Giải trình biến động hợp nhất có nguồn trên VN HOSE dev | **`1/16 → 10/16`** across 6 issuers (`16/16` VI/EN parity, `0` scope/causality violations) | VN Dev Companion 16 cases ([m22_vn_expanded_audit.md](m22_vn_expanded_audit.md)) |
| FinanceBench Dev60 (đo thực tế, tách cột rõ ràng) | **`33/60`** M6 frozen strict (`0` drift), **`54/60`** V2 deterministic, **`55/60`** V2 + judge | M32 measured replay ([m39_offline_abc_ablation.json](m39_offline_abc_ablation.json)) |
| Độ tin cậy & bộ kiểm thử tự động offline | **`1,129 passed, 0 failed`** (`disposition_accuracy = 1.0`, `claim_status_accuracy = 1.0`); cứu **`+2`** ca định lượng FinRank offline (`DVN`, `0` regression, `0` false block) | `scripts.run_offline_checks` & Commit 4 ([m39_offline_abc_ablation.md](m39_offline_abc_ablation.md)) |

**Không công bố như kết quả đo độc lập ở thời điểm hiện tại:**
- ~~`0/43 → 11/43`~~ (hai scorer khác nhau chấm cùng predictions M30, không phải mức tăng kỹ thuật).
- ~~M37 `+7`~~ làm kết quả tự động (gate JSON M37 là `0/11 → 1/11`, `promotion_gate_passed: false`).
- ~~Dev60 `56/60` hoặc `57/60`~~ (mới là ngoại suy/dự kiến từ 1–2 ca lẻ, chưa chạy lại đủ 60 câu).
- ~~Onboarding 6 issuer sản xuất~~ (là diễn tập fixture `tests/test_m38_operational_drill_and_onboarding.py:L186`) và ~~M39 analyst time saved~~ (`unmeasured`).

---

## 5. Có đáng chi `$1.50` tiếp không?

### Kết luận chốt (chọn 1 trong 3 phương án): **`Chưa đủ dữ liệu để quyết định (Inconclusive)` — chưa đề xuất chạy ngay full run `$1.50`.**

**Lý do kỹ thuật rõ ràng:**
1. **Nhánh an toàn & Evidence Ledger (Commit 2) đã hoàn tất và đủ chuẩn triển khai thử nghiệm nội bộ:** per-operand provenance thật, tách hằng số/user input, dependency giữa bước tính, chặn được lật dấu/sai cột kỳ/năm vắng mặt/nguyên nhân không dẫn chứng/sai dòng (`b06c4f9b`), `0` false blocks trên tập đối chứng và `1,129/1,129` tests pass.
2. **Nhánh tăng accuracy chưa đạt gate hai-issuer trên offline replay:** Config C chỉ đạt **`+2` trên DVN và `+0` trên EOG** (`both_issuers_improved = false`), đồng thời **`83/130` (`63.8%`)** câu FinRank (đặc biệt toàn bộ nhóm EOG định lượng nhiều bảng và 58 câu định tính) cần inference mới (`requires_live_inference`) nên dữ liệu offline hiện tại **chưa đủ chứng minh** full run `$1.50` sẽ đem lại mức tăng rộng trên cả DVN & EOG mà không lãng phí ngân sách.

### Phần cần inference mới, lợi ích kỳ vọng & dự toán riêng cho pha tiếp theo

| Lựa chọn tiếp theo | Phạm vi cần live inference | Lợi ích kỳ vọng | Dự toán riêng (`Groq $0.33/$0.71`, 1 `LLMBudgetTracker` chung) |
|---|---|---|---|
| **Phương án đề xuất trước — Paid Mini-Probe có kiểm soát** | Chạy lại đúng **14 ca M37 ghép cặp (7 DVN + 7 EOG)** + **2 ca Dev60 (`00702`, `01981`)** qua pipeline Commit 2+3 mới (có shadow critic `20B`) | Xác minh trực tiếp xem Commit 2+3 + retrieval `da04392` có mở được gain trên **cả DVN lẫn EOG** hay không trước khi bỏ `$1.50` | **`~$0.15 – $0.25`** (`~25–35` calls, có cache SQLite) |
| **Phương án Full Qualification Run** *(chỉ chạy sau khi được phê duyệt ngân sách hoặc sau khi Mini-Probe vượt gate 2 issuer)* | (a) FinRank 130 full unseeded `120B` + `20B` shadow judge (`83+` câu `requires_live_inference` hoặc full 130 đồng nhất SHA); (b) Official PyPI `ragas==0.4.4` đủ 60 câu Dev60 | Có một bảng điểm single-SHA đầy đủ 130 câu FinRank + 60 câu Official RAGAS cho báo cáo kỹ thuật | **`~$1.55` tổng** (`~$1.15` FinRank 130 + `20B` shadow + `~$0.40` Official RAGAS 60q) |

---

*Điểm dừng cuối cùng đã đạt: toàn bộ 5 commit đã hoàn tất ở `$0.00` (`hosted_calls = 0`), chưa thực hiện bất kỳ lời gọi API trả phí nào.*
