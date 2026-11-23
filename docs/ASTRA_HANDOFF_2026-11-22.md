# FilingScope — handoff for GPT-6.2 Astra

**Mục đích:** dùng repo và số liệu hiện có để lập lại kế hoạch thực thi từ đầu, chọn phạm vi đủ thực tế để có demo Windows dùng được trước **20/12/2026**. Đây là dự án sản phẩm; ưu tiên vận hành được, câu trả lời có căn cứ và bàn giao dễ chạy. Không coi đây là đề tài nghiên cứu cần thêm kiến trúc mới.

## 1. Yêu cầu và quyết định đã có từ người dùng

- Model sinh/diễn đạt ưu tiên **Groq `openai/gpt-oss-120b`**. Chi phí Groq không phải lý do để dùng model yếu hơn.
- **Không dùng local Qwen**; người dùng đánh giá model đó quá yếu.
- Có thể tải hồ sơ SEC công khai nếu nguồn/dữ liệu hiện tại thiếu. Ghi lại URL, accession và SHA-256 để có thể tái lập.
- Người dùng vừa quyết định **không theo PageIndex làm kiến trúc sản phẩm**; dùng lại luồng architecture cũ. PageIndex chỉ được xem như thí nghiệm đã làm, không được yêu cầu cài hay chạy trong demo.
- Giữ nguyên working tree. Nhiều thay đổi hiện chưa commit; không reset/revert hàng loạt. Astra cần đọc `git status --short`, diff và file untracked trước khi sửa.
- Nếu có xung đột kiến trúc/metric không giải thích được hoặc hai cách sửa cùng một lỗi đều thất bại, dừng và viết handoff có repro, bằng chứng và hai cách đã thử để Astra quyết định.

## 2. “Architecture cũ” thực sự gồm gì

Architecture hiện có trong repo là modular monolith chạy local, có hai mặt phẳng: **Research Plane** tìm và tổ chức nguồn, **Evidence Control Plane** xác minh dữ kiện trước khi trả lời.

```mermaid
flowchart TD
  SEC[SEC 10-K / 10-Q PDF, HTML và Company Facts]
  PREP[Chuẩn bị offline: kiểm hash, trích trang/bảng, metadata và XBRL snapshot]
  INDEX[Chunk + frozen dense index + statement ranker]
  SEC --> PREP --> INDEX

  Q[Câu hỏi từ UI hoặc CLI] --> APP[Shared application runtime]
  APP --> ROUTER[Intent/risk router + corpus map]
  ROUTER --> FAST[FAST: statement-aware / dense retrieval]
  ROUTER --> RESEARCH[RESEARCH: LangGraph supervisor]
  ROUTER --> UNSUP[UNSUPPORTED: trả lý do, không gọi worker]
  RESEARCH --> WORKERS[Filing PDF worker + table worker + SEC Company Facts worker]
  FAST --> EVIDENCE[Evidence candidates]
  WORKERS --> EVIDENCE
  EVIDENCE --> LEDGER[Request-scoped Evidence Ledger]
  LEDGER --> POLICY[Typed features + deterministic Python candidate policy]
  POLICY --> SUFF[Evidence sufficiency / gap analysis]
  SUFF --> CALC[Financial reasoner: Decimal, kiểm kỳ/đơn vị/toán hạng]
  CALC --> WRITER[Grounded writer / Groq GPT-OSS 120B khi cần diễn đạt]
  WRITER --> VERIFY[Claim + numeric + citation verifier]
  VERIFY --> RELEASE[VERIFIED / PARTIAL / WITHHELD / ABSTAIN]
  RELEASE --> OUT[Câu trả lời, nguồn, trang PDF, công thức hoặc lý do thiếu]

  JE[Vận hành thử Jev/Groq semantic observer] -. tín hiệu chấm candidate, không có quyền release .-> POLICY
  HYBRID[BM25 + dense + lexical → RRF → cross-encoder rerank] -. benchmark/ablation; chưa là đường mặc định .-> FAST
```

**Vai trò cần phân biệt khi Astra quyết định lại:**

| Thành phần | Có trong repo? | Vai trò/thực trạng đã đo |
|---|---|---|
| Dense + statement ranker | Có; đây là đường demo đang được cấu hình | Dense là baseline retrieval tốt nhất trên FinanceBench P1; statement ranker có ích cho câu hỏi bảng tài chính. |
| BM25 / hybrid RRF | Có trong evaluator/retrieval experiments | Đã benchmark; thấp hơn Dense trên bộ 150 câu. Không mặc định bật chỉ vì tên “hybrid”. |
| Cross-encoder reranker | Có trong HybridRetriever | Cải thiện MRR/nDCG so với hybrid RRF, nhưng vẫn không vượt Dense về Recall@10/AllEvidence@10 và chậm hơn nhiều. Cần cân nhắc lại chỉ khi có cohort phù hợp và lợi ích answer-level. |
| Jev (`typesafe/jev-1.14`) | Có observer adapter và live evaluation | Jev đúng 10/14 shared binary judgments, deterministic 8/14, Groq observer 9/14; nhưng **policy không đổi 0/18**, giữ 5/5 hard rejection. Jev chưa phải decision authority trong runtime. |
| Groq semantic observer | Có thí nghiệm riêng | Đúng 11/16 successes, có 5/10 false-support trên matched negatives; không thay đổi dispositions. Không nên ngầm bật làm gate. |
| Python candidate/release policy | Có, đang giữ quyền quyết định | Xác minh company, metric, period, unit, source, revision và hard rejection một cách xác định. Đây là nguồn thẩm quyền hiện tại. |
| Groq GPT-OSS 120B writer/translator | Có integration | Dùng sau khi đã thu thập evidence để viết narrative/VI↔EN; không dùng làm nguồn dữ kiện hay phép tính. Không dùng Qwen. |
| PageIndex | Có code/thí nghiệm mới trong working tree | Người dùng đã loại khỏi kiến trúc sản phẩm. Launcher đã được đổi về `retrieval-policy statement`; giữ số liệu cũ để tham khảo, không đưa PageIndex vào prerequisite của demo. |

Sơ đồ nguồn cho Research/Evidence Control Plane nằm trong [G7_RESEARCH_REPORT.md](G7_RESEARCH_REPORT.md); mô tả runtime và retrieval cũ ở [ARCHITECTURE.md](ARCHITECTURE.md). Số liệu Jev ở [G5_JEV_LIVE_PROTOCOL.md](G5_JEV_LIVE_PROTOCOL.md) và Groq observer ở [G5_GROQ_OBSERVER.md](G5_GROQ_OBSERVER.md).

## 3. Bằng chứng hiện tại — không gộp các cohort

### Retrieval

- FinanceBench Public: 150 câu, company split 60 development / 45 validation / 45 held-out; 84 PDFs, 12,013 trang. Hash và input inventory đã được kiểm.
- Baseline theo 10 **trang vật lý duy nhất** của v2: Dense Recall@10 **0.420**, AllEvidence@10 **0.373**.
- Baseline P1 theo top-10 chunk/page result: Dense Recall@10 **0.4167**, complete evidence pages **0.3733**. Giữ hai cách tính tách biệt.
- So sánh retrieval P1 chi tiết: Dense Recall@10 **0.4167**, AllEvidence@10 **0.3733**, MRR@10 **0.2496**, nDCG@5 **0.2442**, p50/p95 **94.9/121.7 ms**. Hybrid RRF **0.3167/0.2600**, **0.1315/0.1287**, p50/p95 **1374/1728 ms**. Hybrid+reranker **0.3100/0.2600**, **0.2044/0.1897**, p50/p95 **1741/2053 ms**. Dense thắng tổng thể; reranker cải thiện hybrid nhưng chưa thắng Dense. Xem [RETRIEVAL_BENCHMARK_RESULTS.md](RETRIEVAL_BENCHMARK_RESULTS.md).

### Answer quality

- Groq 120B trên FinanceBench 150: A0 trả lời **69/150** (46% coverage), numeric exact **4/116 = 3.45%**. A1/A2 cũng 4/116. Đây là score thấp; cần chẩn đoán và phải công bố trong bàn giao, không được lấy cohort nhỏ để che.
- Latest internal PG/Cisco FY2026 cohort ở `.local/acceptance-2026-dense-tree-groq-120b-v6-score.json`: **8/8** numeric exact, **8/8** accession, **8/8** required PDF page, **4/4** correct abstention; coverage **8/12 = 66.7%**, p50/p95 **141/2,034 ms**. Answer generation dùng 0 Groq calls; 6 translation calls, estimated **$0.00105270**.
- Cohort PG/Cisco chỉ có 12 câu, đã bị dùng trong lúc sửa runtime, và không có narrative flow. Đây là regression smoke, **không phải nghiệm thu độc lập**.
- `data/acceptance-2026-v2/score-groq-120b*.json` là kết quả cũ; một bản ghi 0/8 strict page-source trước khi sửa link nguồn. Dùng `.local/...v6-score.json` làm score nội bộ mới nhất; không trộn các lần chạy.

### Release readiness

- M0: **đạt**.
- M1: **một phần** — HTTP/CLI cùng gọi `answer_question`; đã kiểm một câu số tiếng Anh qua CLI/API và mở được trang PDF. Chưa kiểm launcher từ checkout sạch, chưa kiểm toàn luồng sau khi sửa `demo.ps1`.
- M2: **một phần** — graph, Dense/statement, Company Facts, table evidence, Decimal calculator, verifier có sẵn; chưa xác nhận đủ bốn flows end-to-end trên cohort độc lập.
- M3: **một phần** — UI chọn auto/VI/EN, Groq translator và answer writer có; chưa kiểm cả bốn flows × hai ngôn ngữ. Không hứa offline cho AI-assisted narrative/translation vì user đã loại local Qwen.
- M4: **chưa đạt** — chưa có independent acceptance corpus và final report mới.
- Deploy: demo là local loopback single-user; chưa có host công khai/auth/multi-user. Đó không nhất thiết phải chặn demo tháng sau, nhưng phải ghi rõ giới hạn.

## 4. Working tree và lệnh gần nhất

- Repo: `D:\Project\filingscope`, branch `main`; có nhiều file modified và untracked thuộc v2. **Không reset/revert hàng loạt.**
- `demo.ps1` hiện trỏ `--retrieval-policy statement`, yêu cầu `GROQ_API_KEY`, chạy Groq provider với cap kỹ thuật `$20`/session, bundle `data/acceptance-2026-v2`; bundle hiện dùng PG/Cisco FY2026. Cap này chưa phải giới hạn ngân sách do người dùng đặt.
- README và implementation checkpoint đã được cập nhật để bỏ PageIndex khỏi đường chạy và chỉ rõ acceptance nội bộ.
- Lần chạy test gần nhất:  
  `uv run --locked python -m pytest tests/test_pageindex_retriever.py tests/test_filing_bundle.py tests/test_local_research.py tests/test_specialist_graph.py -q`  
  **118 passed, 1 failed**. Fail là test PageIndex phụ kỳ vọng section path ngắn `Consolidated Balance Sheets`, nhưng runtime trả path phân cấp `Financial Statements / Consolidated Balance Sheets`. Vì PageIndex đã bị de-scope, Astra nên quyết định revert phần thử nghiệm PageIndex vừa thêm hoặc cập nhật test; đừng để nhánh phụ làm hỏng luồng production cũ.
- Parser của PowerShell launcher từng được kiểm tra trước lần đổi retrieval-policy gần nhất; **chưa được parse lại** sau thay đổi này. Chưa có clean Windows checkout run.

## 5. Việc Astra cần làm trước khi viết plan mới

1. Audit `git status --short`, toàn bộ v2 diffs/untracked và các source/docs trên. Tách code hiện có, experiment, stale artifact và regression mới.
2. Chốt ADR kiến trúc cho demo thực tế: dùng D8 research/evidence-control flow, Dense + statement ranker làm baseline; PageIndex không nằm trong product path. Đưa Jev, hybrid/RRF, rerank vào bảng “bật khi nào” dựa trên benchmark và answer-level evidence, không mặc định tích hợp hết.
3. Đưa ra kế hoạch theo dependency tới 20/12/2026. Ưu tiên một luồng Windows chạy được từ đầu tới cuối; không xây lại repository hoặc thêm service nếu không giải quyết blocker cụ thể.
4. Chọn hai SEC 10-K chưa bị dùng để tune runtime. Đóng băng URL/accession/SHA và answer evidence trước khi predict. Mỗi filing: 10 ý định gốc (3 numeric, 2 calculation, 2 narrative, 3 unsupported), mỗi câu cả tiếng Việt và tiếng Anh → **40 prediction rows**. Filing thứ nhất dùng phát triển; filing thứ hai giữ nghiệm thu.
5. Giữ FinanceBench Public 150 là public replay. Tách retrieval score khỏi grounded answer score. Chấm bằng đáp án/evidence đã freeze, ghi per-case và mẫu số; không gọi LLM judge là ground truth.
6. Bàn giao demo `.\demo.ps1`, API/UI source links, 4 flows × 2 ngôn ngữ, operator runbook, model/provider/cost metadata và danh sách chất lượng chưa đạt. Groq được phép; local Qwen không dùng.

### Tiêu chí bàn giao cần đề xuất lại

- Clean Windows environment mở được demo bằng một lệnh, không cần clone PageIndex hay tải benchmark 84 PDF.
- Mỗi một trong bốn flows (số, ratio có operands, narrative, unsupported) chạy được bằng VI và EN; citations mở đúng PDF page, ratio links tới đủ hai operands, unsupported nêu lý do.
- Có prediction artifacts gắn hash corpus/config/question/model và resume an toàn.
- Báo grounded answer accuracy, answer accuracy, coverage, release risk, abstentions, p50/p95, số call/token/ước tính phí; FinanceBench 150 và independent SEC 40 được báo riêng.
- Nếu benchmark chất lượng vẫn thấp, vẫn có thể giao demo chức năng với score/giới hạn nhìn thấy rõ; không tuyên bố đạt production accuracy.

## 6. Prompt dán cho Astra

> Bạn là GPT-6.2 Astra, phụ trách thiết kế lại kế hoạch FilingScope từ trạng thái repo thật, không từ giả định trong plan cũ. Trước hết hãy audit working tree, architecture D8, các file v2 mới, benchmark artifacts và các kết quả trong handoff này. Giữ nguyên mọi thay đổi chưa commit.
>
> Hãy trả lời trước bằng một **kế hoạch mới**, không bắt đầu viết lại repository hàng loạt. Nói rõ: (1) nên tiếp tục hay viết lại từng phần và lý do; (2) architecture sản phẩm local Windows từ UI/CLI đến nguồn/citation; (3) Jev, Dense/statement, BM25/hybrid/RRF và cross-encoder reranker thành production, optional hay chỉ benchmark, dựa trên số liệu đã đo; (4) từng milestone theo dependency, effort/risk, acceptance criteria và lệnh kiểm tra; (5) cách tạo SEC 40 independent acceptance mà không leakage; (6) chính xác việc đầu tiên sẽ code sau khi plan được chốt.
>
> Ràng buộc người dùng: hạn demo là 20/12/2026; dùng Groq `openai/gpt-oss-120b`, không dùng local Qwen, chi phí Groq không phải blocker, được tải SEC filings công khai nếu thiếu, và không dùng PageIndex làm product architecture. D8 specialist graph/evidence-control là baseline để đánh giá. Tách benchmark retrieval khỏi grounded answer accuracy; công khai score FinanceBench thấp và giới hạn demo. Nếu một lỗi khó giải thích sau hai cách sửa, dừng với repro + evidence để người dùng quyết định.
