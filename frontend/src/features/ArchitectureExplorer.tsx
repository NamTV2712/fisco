import React, { useEffect, useState } from "react";
import { LayoutGroup } from "motion/react";
import {
  ArrowRight,
  Check,
  Copy,
  Cpu,
  Database,
  FileSearch,
  GitBranch,
  Globe,
  Image as ImageIcon,
  Layers,
  Lock,
  Pause,
  Play,
  RefreshCw,
  ScanText,
  Server,
  ShieldCheck,
  Terminal,
  Upload,
} from "lucide-react";
import { MCP_TOOLS, ROUTE_BUDGETS } from "@/data/content";
import { type Lang } from "@/lib/i18n";
import { Badge, Button, Panel } from "@/components/ui/primitives";
import { AnimatedSwap, SegmentedPill, SelectableBox, SelectionDot } from "@/components/ArcMotion";

type ArchLens = "topology" | "retrieval" | "sec_live" | "vn_ocr" | "boundaries" | "mcp";

interface ArchNodeSpec {
  id: string;
  layerEn: string;
  layerVi: string;
  titleEn: string;
  titleVi: string;
  subEn: string;
  subVi: string;
  x: number;
  y: number;
  w: number;
  h: number;
  tone: "primary" | "accent" | "positive" | "warning" | "neutral";
  modules: string;
  cost: string;
  summaryEn: string;
  summaryVi: string;
  inputsEn: string;
  inputsVi: string;
  outputsEn: string;
  outputsVi: string;
  guaranteeEn: string;
  guaranteeVi: string;
  targetRoute: string;
}

const TOPOLOGY_NODES: ArchNodeSpec[] = [
  {
    id: "surfaces",
    layerEn: "Plane 1 · Dual FastAPI & Agent Surfaces",
    layerVi: "Tầng 1 · Hai tầng FastAPI & Cổng Agent",
    titleEn: "Single-User Workspace · Enterprise Pilot · 10-Tool MCP",
    titleVi: "Workspace Cá nhân · Enterprise Pilot · MCP 10 Công cụ",
    subEn: "FastAPI NDJSON (1 slot / HTTP 409) · Pilot Async PG Jobs (HTTP 202) · stdio JSON-RPC",
    subVi: "FastAPI NDJSON (1 luồng / HTTP 409) · Pilot Job PostgreSQL (HTTP 202) · MCP stdio",
    x: 200, y: 34, w: 650, h: 62, tone: "neutral",
    modules: "scripts/run_local_research.py · src/enterprise/pilot_api.py · src/mcp/sec_server.py",
    cost: "$0 · Local / Pilot",
    summaryEn: "FiSco exposes two FastAPI apps over shared PostgreSQL 17: a single-user loopback workspace streaming NDJSON progress (plus the read-only bilingual Workspace Copilot) and an authenticated Enterprise Pilot queuing jobs for a separate worker. External AI agents connect over stdio MCP sharing the same SHA-256 cache.",
    summaryVi: "FiSco vận hành hai ứng dụng FastAPI trên chung PostgreSQL 17: không gian cá nhân phát tiến độ NDJSON trực tiếp (cùng Trợ lý Copilot chỉ đọc) và bản Pilot doanh nghiệp xếp hàng tác vụ cho worker tách biệt. AI Agent ngoài kết nối qua MCP dùng chung kho cache SHA-256.",
    inputsEn: "Question (VI/EN), source_mode (frozen | live_sec | vn_filings), knowledge_as_of cutoff, optional pinned ID / upload",
    inputsVi: "Câu hỏi (VI/EN), source_mode (frozen | live_sec | vn_filings), mốc ngày công bố, tùy chọn ghim hồ sơ / tải PDF",
    outputsEn: "Live NDJSON stage stream or HTTP 202 job_id + Verified answer, cells, Decimal formulas, PDF.js locators",
    outputsVi: "Luồng NDJSON trực tiếp hoặc HTTP 202 job_id + Kết quả xác minh, bảng số liệu, công thức Decimal, tọa độ PDF",
    guaranteeEn: "CSP locked (default-src 'self'), zero secrets in browser, byte-identical provenance parity across UI, CLI & MCP.",
    guaranteeVi: "Khóa CSP nghiêm ngặt (default-src 'self'), không lộ khóa API ở trình duyệt, đồng nhất tuyệt đối giữa UI, CLI và MCP.",
    targetRoute: "/workspace/research",
  },
  {
    id: "router",
    layerEn: "Plane 2 · LangGraph Graph 1 (ComplexityRouter)",
    layerVi: "Tầng 2 · Đồ thị LangGraph 1 (ComplexityRouter)",
    titleEn: "FinancialQuestionPlan · FilingScope · ComplexityRouter",
    titleVi: "Lập kế hoạch câu hỏi · Phạm vi hồ sơ · Định tuyến LangGraph",
    subEn: "Deterministic Requirement Extractor · RouteBudget · Cutoff & Exclusion Guards",
    subVi: "Trích xuất yêu cầu tất định · Ngân sách tuyến · Chặn bẫy phạm vi, FX & tư vấn đầu tư",
    x: 170, y: 140, w: 710, h: 72, tone: "accent",
    modules: "src/agent/complexity_router.py · src/decision/financial_question_plan.py · src/research/filing_scope.py",
    cost: "$0 · Deterministic",
    summaryEn: "Frozen SEC runs two compiled LangGraph StateGraphs. Graph 1 (ComplexityRouter) extracts required metrics, periods, scopes, and formula DAGs, checks source availability, and locks hard ceilings into FAST, RESEARCH, or UNSUPPORTED before any search runs.",
    summaryVi: "Luồng Frozen SEC dùng hai StateGraph LangGraph biên dịch sẵn. Đồ thị 1 (ComplexityRouter) trích xuất chỉ tiêu, kỳ báo cáo, phạm vi hợp nhất/riêng lẻ, kiểm tra sẵn có và khóa cứng ngân sách vào FAST, RESEARCH hoặc UNSUPPORTED trước khi tìm kiếm.",
    inputsEn: "Normalized EN/VI question, CorpusMap aliases, knowledge_as_of cutoff",
    inputsVi: "Câu hỏi song ngữ, bí danh công ty CorpusMap, ngày chốt công bố",
    outputsEn: "Typed FinancialQuestionPlan + RouteBudget + Request-scoped EvidenceLedger",
    outputsVi: "Kế hoạch FinancialQuestionPlan + Ngân sách tuyến + Sổ bằng chứng phiên",
    guaranteeEn: "Blocks investment advice, unsupported FX exclusions, future periods, and scope collisions at 0 retrieval/LLM spend.",
    guaranteeVi: "Chặn ngay tư vấn cổ phiếu, yêu cầu loại trừ FX ngoài phạm vi, kỳ tương lai và lệch phạm vi ở mức 0 chi phí.",
    targetRoute: "/methodology",
  },
  {
    id: "fast_lane",
    layerEn: "Route A · Fast Lane",
    layerVi: "Tuyến A · Luồng nhanh (FAST)",
    titleEn: "FAST Path (4 Steps · 1×)",
    titleVi: "Luồng nhanh FAST (4 bước · 1×)",
    subEn: "direct_sources -> analyst · 24.6 ms P&G hit",
    subVi: "Đọc thẳng XBRL/Bảng · 24,6 ms (0 tìm kiếm)",
    x: 34, y: 248, w: 256, h: 76, tone: "positive",
    modules: "src/agent/specialist_graph.py · direct_sources",
    cost: "2 retr · 3 tools · 1 LLM max",
    summaryEn: "Checks SEC Company Facts or statement tables directly on single-company, single-period lookups. When direct evidence suffices (like P&G FY2026 Total Assets), ranked search is skipped entirely (0 calls, 24.6 ms).",
    summaryVi: "Kiểm tra trực tiếp Company Facts hoặc bảng BCTC cho truy vấn một công ty, một kỳ. Khi bằng chứng trực tiếp đã đủ (như Tổng tài sản P&G FY2026), bỏ qua hoàn toàn bước xếp hạng đoạn văn (0 lượt tìm, 24,6 ms).",
    inputsEn: "Single-issuer FinancialQuestionPlan (budget: 4 steps, 2 retrieval, 10 chunks, 15s)",
    inputsVi: "Kế hoạch 1 doanh nghiệp (trần: 4 bước, 2 truy xuất, 10 đoạn, 15 giây)",
    outputsEn: "Direct XBRL/table evidence records handed to evidence_analyst & claim_verifier",
    outputsVi: "Bản ghi XBRL/bảng tài chính gửi thẳng evidence_analyst và claim_verifier",
    guaranteeEn: "Median 29.2 ms local SEC / 2.27 ms Vietnam VAS with zero unnecessary LLM or search latency.",
    guaranteeVi: "Độ trễ trung vị 29,2 ms trên SEC cục bộ và 2,27 ms trên VN80 mà không tốn độ trễ tìm kiếm hay LLM thừa.",
    targetRoute: "/benchmarks",
  },
  {
    id: "research_lane",
    layerEn: "Route B · LangGraph Graph 2 (SpecialistResearchGraph)",
    layerVi: "Tầng 2B · Đồ thị LangGraph 2 (SpecialistResearchGraph)",
    titleEn: "RESEARCH Path (8 Steps · Send <= 3×)",
    titleVi: "Luồng RESEARCH (8 bước · <= 3×)",
    subEn: "Supervisor -> Send(parallel_filing) -> Sorted Merge -> Facts & Tables",
    subVi: "Supervisor -> Send(<=3 worker) -> Gộp khóa thứ tự -> Số liệu & Bảng",
    x: 308, y: 248, w: 454, h: 76, tone: "accent",
    modules: "src/agent/specialist_graph.py · src/agent/specialists.py",
    cost: "6 retr · 10 tools · 3 LLM max",
    summaryEn: "Fans out filing tasks via LangGraph Send (up to 3 simultaneous workers — e.g. 6 assignments across max 3 concurrent workers). Reducer merges ledger snapshots in sorted order and rejects conflicting chunk writes so results are 100% independent of completion order.",
    summaryVi: "Phân tách song song các tác vụ văn bản qua LangGraph Send (tối đa 3 worker đồng thời — VD: 6 nhiệm vụ chạy song song tối đa 3 luồng). Bộ gộp hợp nhất sổ bằng chứng theo thứ tự cố định và loại bản ghi xung đột nên kết quả độc lập hoàn toàn với thứ tự hoàn tất.",
    inputsEn: "Multi-period, multi-issuer, disclosure, or formula plan (8 steps, 6 retr, 50 chunks, 60s)",
    inputsVi: "Kế hoạch đa kỳ, đa doanh nghiệp, thuyết minh hoặc công thức phức tạp (8 bước, 6 truy xuất, 60s)",
    outputsEn: "Order-independent merged chunks, structured facts & table rows to evidence_analyst",
    outputsVi: "Đoạn trích đã gộp không phụ thuộc thứ tự, số liệu có cấu trúc & dòng bảng tới evidence_analyst",
    guaranteeEn: "Acyclic bounded graph; conflicting worker payloads under one ID are rejected cleanly rather than overwritten.",
    guaranteeVi: "Đồ thị hữu hạn có trần cứng; dữ liệu xung đột giữa các worker trên cùng 1 ID bị loại bỏ an toàn thay vì ghi đè.",
    targetRoute: "/how-it-works/us-sec",
  },
  {
    id: "unsupported_lane",
    layerEn: "Route C · Early Exit",
    layerVi: "Tuyến C · Dừng sớm an toàn",
    titleEn: "UNSUPPORTED (0 Spend)",
    titleVi: "Dừng sớm UNSUPPORTED",
    subEn: "Advisory · FX · Future periods",
    subVi: "Tư vấn CP · FX · Kỳ tương lai",
    x: 780, y: 248, w: 240, h: 76, tone: "warning",
    modules: "src/agent/complexity_router.py · src/decision/policy.py",
    cost: "0 retr · 0 tools · 0 LLM",
    summaryEn: "Terminates cleanly before retrieval when asked for buy/sell advice, unsupported non-GAAP exclusions (like P&G FX-adjusted sales), unresolved issuers, or unfiled future periods.",
    summaryVi: "Dừng an toàn trước khi tìm kiếm khi gặp yêu cầu tư vấn đầu tư, phép loại trừ không hỗ trợ (như doanh thu loại trừ FX của P&G), mã không hợp lệ hoặc kỳ tương lai chưa công bố.",
    inputsEn: "Flagged unsupported / out-of-scope requirement codes",
    inputsVi: "Mã lý do yêu cầu ngoài phạm vi hoặc chưa được hỗ trợ",
    outputsEn: "Typed UNSUPPORTED disposition explaining why and how to rephrase",
    outputsVi: "Trạng thái UNSUPPORTED giải thích minh bạch lý do và gợi ý cách đặt lại câu hỏi",
    guaranteeEn: "Prevents presenting unadjusted GAAP figures as if custom exclusions had been applied.",
    guaranteeVi: "Ngăn hoàn toàn việc trả số liệu GAAP gốc như thể đã thực hiện phép loại trừ tùy biến.",
    targetRoute: "/methodology",
  },
  {
    id: "sec_plane",
    layerEn: "Plane 3A · U.S. SEC Storage & Live EDGAR",
    layerVi: "Tầng 3A · Lưu trữ SEC & Tự kéo EDGAR",
    titleEn: "Frozen Bundle · PostgreSQL 17 Hybrid · Live EDGAR",
    titleVi: "Gói SEC đóng băng · PostgreSQL 17 Lai · Live EDGAR",
    subEn: "pgvector HNSW + GIN tsvector + RRF · Live SourceCache (<=2 req/s)",
    subVi: "pgvector HNSW + GIN tsvector + RRF · Live SourceCache (<=2 req/s)",
    x: 34, y: 378, w: 478, h: 78, tone: "primary",
    modules: "src/retrieval/postgres_retriever.py · src/runtime/live_sec.py · src/ingestion/sec_html_live.py",
    cost: "PG17 Default · -LocalOnly FTS5",
    summaryEn: "Frozen SEC defaults to PostgreSQL 17 hybrid retrieval (pgvector HNSW cosine <=> + GIN tsvector + RRF + optional top-12 cross-encoder) or explicit -LocalOnly SQLite FTS5/BM25. Live SEC resolves CIKs, discovers eligible 10-K/10-Q/8-K & /A filings on or before cutoff, and caches SHA-256 receipts.",
    summaryVi: "Frozen SEC mặc định dùng tìm kiếm lai PostgreSQL 17 (pgvector HNSW cosine + GIN tsvector + RRF + tùy chọn MiniLM top-12) hoặc SQLite FTS5/BM25 khi chọn -LocalOnly. Live SEC tự khám phá 10-K/10-Q/8-K và bản /A hợp lệ theo mốc cutoff với biên nhận SHA-256.",
    inputsEn: "CIK/ticker, eligible document IDs, fiscal period, reporting scope, knowledge_as_of",
    inputsVi: "Mã/CIK, danh sách tài liệu hợp lệ, kỳ tài chính, phạm vi báo cáo, ngày cutoff",
    outputsEn: "Fact-bound HTML/XBRL locators, PDF cell offsets, ranked chunks & SHA-256 receipts",
    outputsVi: "Vị trí ô HTML/XBRL đã khóa, tọa độ PDF, đoạn văn đã xếp hạng & mã băm SHA-256",
    guaranteeEn: "Strict filed_date <= cutoff enforcement; polite 2 req/s EDGAR rate limit; PFGC reservation guard.",
    guaranteeVi: "Ép cứng filed_date <= cutoff; giới hạn lịch sự 2 req/s tới EDGAR; bảo toàn nguyên vẹn kho gốc.",
    targetRoute: "/how-it-works/us-sec",
  },
  {
    id: "vn_plane",
    layerEn: "Plane 3B · Vietnam VAS Auto-Fetch + Upload/OCR",
    layerVi: "Tầng 3B · BCTC Việt Nam, Tự kéo HOSE & Upload OCR",
    titleEn: "VN Cache · HOSE Discovery · PDF/Photo Upload + OCR v5",
    titleVi: "Kho VN · Tự kéo HOSE · Upload PDF/Ảnh + PaddleOCR v5",
    subEn: "TT200/49/210 · Scope Lock · Dark-Redaction + 6 VAS Eq · FTS5/E5",
    subVi: "TT200/49/210 · Khóa Hợp nhất/Riêng lẻ · Che đen + 6 Đẳng thức VAS",
    x: 532, y: 378, w: 488, h: 78, tone: "positive",
    modules: "src/runtime/vietnam_provider.py · src/ingestion/vn_table_extractor.py · src/ingestion/vn_narrative_index.py",
    cost: "$0 · Offline CPU OCR",
    summaryEn: "Selects versioned Vietnamese PDFs by publication date via catalog fetch, HOSE discovery, or user PDF/image upload. Reads native text & coordinates first, invokes offline CPU PaddleOCR v5 on scans with dark-redaction checks, and enforces separate vs. consolidated scope plus standalone Q vs. YTD.",
    summaryVi: "Chọn phiên bản BCTC Việt Nam theo ngày công bố từ kho sẵn có, tự kéo HOSE hoặc tệp PDF/ảnh người dùng tải lên. Đọc văn bản gốc trước, tự kích hoạt PaddleOCR v5 ngoại tuyến cho bản scan có kiểm tra che đen, khóa chặt Hợp nhất/Riêng lẻ và Quý riêng/Lũy kế YTD.",
    inputsEn: "VN ticker/upload (<=38 MiB), consolidated/parent scope, period_end, cutoff date",
    inputsVi: "Mã CK VN/tệp tải lên (<=38 MiB), phạm vi hợp nhất/riêng lẻ, ngày kết thúc kỳ, ngày cutoff",
    outputsEn: "Verified TT200/49/210 cells, exact PDF bboxes, cropped cell PNGs & verbatim narrative quotes",
    outputsVi: "Ô dữ liệu TT200/49/210, tọa độ khung PDF, ảnh cắt PNG từng ô & trích dẫn nguyên văn thuyết minh",
    guaranteeEn: "100% offline OCR weights; no silent FX conversion; undated uploads require explicit selected_source_id.",
    guaranteeVi: "OCR chạy 100% cục bộ không gửi file ra ngoài; không tự quy đổi tỷ giá ngầm; tệp không ghi ngày công bố phải ghim rõ ID.",
    targetRoute: "/how-it-works/vietnam",
  },
  {
    id: "ledger_loop",
    layerEn: "Plane 4 · Evidence Ledger, Policy Engine & Recovery",
    layerVi: "Tầng 4 · Sổ bằng chứng, Chính sách lọc & Phục hồi 2 tầng",
    titleEn: "EvidenceLedger · Candidate Policy (ACCEPT/WEAK/REJECT) · Recovery",
    titleVi: "Sổ bằng chứng · Bộ lọc Chính sách (ACCEPT/WEAK/REJECT) · Phục hồi",
    subEn: "Allowed: TEXT | TABLE | XBRL | DERIVED (No LLM Evidence) · Pre- & Post-Decision Bounded Recovery",
    subVi: "Chỉ nhận: VĂN BẢN | BẢNG | XBRL | TÍNH TOÁN (Cấm nguồn LLM tự sinh) · Bù bằng chứng có trần",
    x: 70, y: 504, w: 900, h: 78, tone: "warning",
    modules: "src/ledger/evidence_ledger.py · src/policy/ · src/agent/adaptive_retrieval.py · src/runtime/offline_recovery.py",
    cost: "$0 Core · Hard-Bounded",
    summaryEn: "Request-scoped blackboard tracking content-hashed IDs across TEXT_EVIDENCE, TABLE_EVIDENCE, XBRL_FACT, and DERIVED_FACT (never LLM_GENERATED). Candidate policy hard-rejects wrong entity/period/basis/contradictions even with high vector similarity. Bounded retries & optional recovery run strictly within caps.",
    summaryVi: "Bảng sổ phiên gắn mã băm SHA-256 cho 4 loại nguồn hợp lệ (tuyệt đối không có nguồn do LLM tự bịa). Bộ lọc chính sách loại cứng sai doanh nghiệp/kỳ/phạm vi/mâu thuẫn dù điểm vector cao. Vòng lặp bù và phục hồi ngoại tuyến chạy nghiêm ngặt trong trần ngân sách.",
    inputsEn: "Merged candidate chunks, structured cells, required operand checklist & coverage rules",
    inputsVi: "Các ứng viên đoạn trích đã gộp, ô số liệu có cấu trúc và danh mục toán hạng bắt buộc",
    outputsEn: "EVIDENCE_SUFFICIENT bound operands OR explicit PARTIAL/ABSTAIN gap diagnosis",
    outputsVi: "Bộ toán hạng đã khóa nguồn (ĐỦ BẰNG CHỨNG) HOẶC danh sách chẩn đoán chính xác mục thiếu",
    guaranteeEn: "Hard rejections cannot be overridden by dense similarity; SHA-256 query signatures prevent duplicate loops.",
    guaranteeVi: "Điểm tương đồng vector cao không thể vượt qua lệnh từ chối cứng; dấu vân tay SHA-256 chặn vòng lặp trùng.",
    targetRoute: "/methodology",
  },
  {
    id: "decimal_engine",
    layerEn: "Plane 5A · Deterministic Math",
    layerVi: "Tầng 5A · Động cơ toán học tất định",
    titleEn: "Python Decimal Engine & Audited Excel Export",
    titleVi: "Động cơ Python Decimal & Xuất Excel công thức sống",
    subEn: "Formula Trees · Sign Normalization (OCF − |CapEx|) · Peer Grids · LibreOffice Recalc",
    subVi: "Cây công thức · Chuẩn hóa dấu dòng tiền · Lưới so sánh · Kiểm lại công thức Excel",
    x: 34, y: 632, w: 478, h: 74, tone: "positive",
    modules: "src/runtime/financial_operation_engine.py · src/runtime/peer_grid_export.py",
    cost: "$0 · Exact Decimal",
    summaryEn: "Converts cited operands to base units and evaluates margins, growth, FCF (operating_cash_flow − abs(capex)), and 8-operand Cash Conversion Cycles in Python Decimal. Retains ordered operand IDs and compiles live openpyxl formulas checked with LibreOffice.",
    summaryVi: "Quy đổi toán hạng về đơn vị cơ sở và tính biên lợi nhuận, tăng trưởng, FCF (OCF − |CapEx|), Chu kỳ tiền mặt 8 toán hạng bằng Python Decimal. Lưu giữ đầy đủ mã nguồn từng biến và biên dịch công thức Excel sống kiểm định qua LibreOffice.",
    inputsEn: "Unit-, scope-, and period-locked operands from EvidenceLedger",
    inputsVi: "Các toán hạng đã khóa đơn vị, phạm vi và kỳ từ Sổ bằng chứng",
    outputsEn: "DERIVED_FACT calculation trees + audited .xlsx workbooks",
    outputsVi: "Cây tính toán DERIVED_FACT + tệp Excel .xlsx công thức động",
    guaranteeEn: "Solves 100% of VN80 (80/80) and 87.3% of SEC 150 (131/150) with 0 external LLM calls.",
    guaranteeVi: "Giải quyết 100% VN80 (80/80) và 87,3% SEC 150 (131/150) với 0 lần gọi LLM ngoài.",
    targetRoute: "/workspace/analysis",
  },
  {
    id: "llm_writer",
    layerEn: "Plane 5B · Optional Bounded LLM Layer",
    layerVi: "Tầng 5B · Tầng LLM có điều kiện & Giới hạn ngân sách",
    titleEn: "Grounded Writer & Evidence-Gated Reader (Opt-In)",
    titleVi: "Bộ viết gắn nguồn & Đọc thuyết minh khóa bằng chứng (Tùy chọn)",
    subEn: "Groq openai/gpt-oss-120b · Isolated Ledger Check · Deterministic Fallback",
    subVi: "Groq openai/gpt-oss-120b · Kiểm định trên sổ cô lập · Tự lùi về bộ dựng tất định",
    x: 532, y: 632, w: 488, h: 74, tone: "neutral",
    modules: "src/generation/grounded_writer.py · src/runtime/evidence_gated_llm_reader.py · src/generation/groq_translation.py",
    cost: "Optional · Budget Capped",
    summaryEn: "Optional Groq openai/gpt-oss-120b handles supported prose writing, bilingual translation, or (when explicitly enabled) an evidence-gated reader evaluated in an isolated ledger. Only a winning VERIFIED or PARTIAL candidate can replace an earlier result.",
    summaryVi: "Mô hình Groq openai/gpt-oss-120b tùy chọn chỉ phục vụ viết giải trình, dịch thuật hoặc (khi bật tường minh) đọc bù thuyết minh trên một sổ bằng chứng cô lập. Chỉ kết quả đạt VERIFIED hoặc PARTIAL mới được phép thay thế kết quả trước.",
    inputsEn: "Approved verbatim evidence & verified facts only (never raw unverified dumps)",
    inputsVi: "Chỉ nhận bằng chứng đã duyệt và số liệu đã xác minh (không nhận dữ liệu thô)",
    outputsEn: "Cited prose claims [Source N] queued for Claim Verifier",
    outputsVi: "Câu giải trình gắn chặt thẻ [Source N] chuyển qua Cổng kiểm định",
    guaranteeEn: "Off by default for recovery; writer API key alone never turns on speculative fallback.",
    guaranteeVi: "Tắt mặc định cho cơ chế đọc bù; cấu hình khóa API viết văn không tự bật suy đoán ngoài kiểm soát.",
    targetRoute: "/privacy",
  },
  {
    id: "verifier",
    layerEn: "Plane 6 · Sole Fail-Closed Release Authority",
    layerVi: "Tầng 6 · Cổng kiểm định & Phê duyệt phát hành duy nhất",
    titleEn: "Atomic Claim Verifier & Fail-Closed Release Policy",
    titleVi: "Kiểm định từng nhận định & Chính sách phát hành Fail-Closed",
    subEn: "Single-Sentence Support · <=1 Budgeted Math Recheck (0 Extra Calls) -> VERIFIED | PARTIAL | ABSTAIN | REJECTED",
    subVi: "Kiểm từng câu trích dẫn · <=1 lượt kiểm lại toán (0 gọi thêm) -> VERIFIED | PARTIAL | ABSTAIN | REJECTED",
    x: 110, y: 734, w: 830, h: 68, tone: "primary",
    modules: "src/verification/claim_verifier.py · src/verification/response_policy.py",
    cost: "$0 · Mandatory Gate",
    summaryEn: "Splits drafts into atomic claims, verifies every number and single-sentence qualitative citation against the EvidenceLedger, allows at most 1 budgeted arithmetic correction with 0 extra retrieval/LLM calls, and withholds rejected drafts completely.",
    summaryVi: "Tách bản nháp thành từng nhận định nguyên tử, đối chiếu mọi con số và câu trích dẫn định tính trên đúng 1 câu nguồn trong Sổ bằng chứng, cho phép tối đa 1 lượt sửa lỗi số học (0 gọi thêm) và giữ kín toàn bộ bản nháp không đạt chuẩn.",
    inputsEn: "Draft claims, DERIVED_FACT calculation trees, EvidenceLedger provenance",
    inputsVi: "Nhận định nháp, cây tính toán DERIVED_FACT và hồ sơ nguồn trong Sổ bằng chứng",
    outputsEn: "Audited disposition + clickable PDF.js / HTML locators & SHA-256 receipt",
    outputsVi: "Trạng thái kiểm định cuối cùng + liên kết mở trang PDF.js / HTML gốc và biên nhận SHA-256",
    guaranteeEn: "Conservative aggregation (contradicted/unsupported overrides supported); 488/488 SEC & 106/106 VN spans reopened.",
    guaranteeVi: "Cơ chế gộp bảo thủ (1 câu mâu thuẫn phủ quyết toàn bộ); 488/488 vùng SEC & 106/106 ô VN mở lại chính xác.",
    targetRoute: "/benchmarks",
  },
];

type TraceKey = "sec_fast" | "adaptive_loop" | "vn_ocr_fetch" | "fail_closed";

const TOPOLOGY_TRACES: Record<
  TraceKey,
  {
    labelEn: string;
    labelVi: string;
    summaryEn: string;
    summaryVi: string;
    nodes: string[];
    highlightLoop?: boolean;
  }
> = {
  sec_fast: {
    labelEn: "FAST Direct Hit (P&G · 24.6 ms)",
    labelVi: "FAST Trực tiếp (P&G · 24,6 ms)",
    summaryEn: "P&G FY2026 Total Assets: ComplexityRouter classifies FAST -> direct_sources reads XBRL Assets + Balance Sheet (0 ranked searches) -> EvidenceLedger complete -> VERIFIED ($126.521B, 0 LLM calls).",
    summaryVi: "Tổng tài sản P&G FY2026: ComplexityRouter định tuyến FAST -> direct_sources đọc thẳng XBRL Assets + Bảng CĐKT (0 tìm kiếm xếp hạng) -> Sổ bằng chứng đủ -> VERIFIED (126,521 tỷ USD, 0 gọi LLM).",
    nodes: ["surfaces", "router", "fast_lane", "sec_plane", "ledger_loop", "decimal_engine", "verifier"],
  },
  adaptive_loop: {
    labelEn: "RESEARCH Fan-Out & Recovery",
    labelVi: "RESEARCH Song song & Bù bằng chứng",
    summaryEn: "Cisco Segments / Multi-Operand Calc: RESEARCH emits LangGraph Send (<=3 parallel workers) -> Sorted deterministic merge -> Table worker checks rows & runs targeted follow-up if a table is missing -> Claim Verifier -> VERIFIED.",
    summaryVi: "Phân khúc Cisco / Công thức đa toán hạng: RESEARCH chạy LangGraph Send (<=3 worker song song) -> Gộp khóa thứ tự -> table_worker kiểm dòng bảng và tự phát truy vấn bổ sung nếu thiếu bảng -> Claim Verifier -> VERIFIED.",
    nodes: ["surfaces", "router", "research_lane", "sec_plane", "ledger_loop", "research_lane", "ledger_loop", "decimal_engine", "verifier"],
    highlightLoop: true,
  },
  vn_ocr_fetch: {
    labelEn: "Vietnam VAS + Upload / OCR v5",
    labelVi: "BCTC Việt Nam + Tự kéo / OCR v5",
    summaryEn: "VCB vs TCB or Uploaded Scanned PDF: VietnamVasProvider enforces cutoff & Consolidated/Parent lock -> Native extractor or offline PaddleOCR v5 + dark-redaction & 6 VAS equations -> Decimal spread -> VERIFIED ($0 LLM).",
    summaryVi: "So sánh VCB vs TCB hoặc PDF scan tải lên: VietnamVasProvider khóa mốc cutoff và phạm vi Hợp nhất/Riêng lẻ -> Bóc bảng trực tiếp hoặc PaddleOCR v5 ngoại tuyến + kiểm tra che đen & 6 đẳng thức VAS -> Decimal -> VERIFIED ($0 LLM).",
    nodes: ["surfaces", "router", "research_lane", "vn_plane", "ledger_loop", "decimal_engine", "verifier"],
  },
  fail_closed: {
    labelEn: "Fail-Closed Guard (FX / Missing D&A)",
    labelVi: "Chốt chặn Fail-Closed (FX / Thiếu D&A)",
    summaryEn: "P&G FX-excluded sales exits early at UNSUPPORTED (0 searches). Missing cash-flow D&A or future FY2030 halts at EvidenceLedger (NO_PROGRESS) -> Verifier releases transparent ABSTAIN with zero guessed numbers.",
    summaryVi: "Yêu cầu loại trừ FX của P&G dừng sớm tại UNSUPPORTED (0 tìm kiếm). Thiếu khấu hao D&A hoặc hỏi năm FY2030 dừng tại Sổ bằng chứng (NO_PROGRESS) -> Cổng kiểm định trả ABSTAIN minh bạch, 0 số bịa.",
    nodes: ["surfaces", "router", "unsupported_lane", "ledger_loop", "verifier"],
    highlightLoop: true,
  },
};

const LOOP_SIM_STEPS = [
  {
    id: 1,
    tagEn: "Stage 1 · Hybrid Recall",
    tagVi: "Bước 1 · Truy xuất lai",
    status: "accent" as const,
    titleEn: "pgvector HNSW (768-d Nomic) + GIN tsvector -> RRF 1/(60+rank) + optional top-12 MiniLM",
    titleVi: "pgvector HNSW (Nomic 768d) + GIN tsvector -> Hợp nhất RRF 1/(60+rank) + tùy chọn MiniLM top-12",
    detailEn: "Filters strictly by document ID, market, reporting scope, and published_on <= cutoff. Binds Operating Income & Revenue into request-scoped EvidenceLedger while caching (query, scope, top-k) to save budget.",
    detailVi: "Lọc cứng theo mã tài liệu, thị trường, phạm vi hợp nhất/riêng lẻ và mốc ngày công bố. Khóa Lợi nhuận hoạt động & Doanh thu vào Sổ bằng chứng và lưu đệm (query, scope, top-k) để tiết kiệm ngân sách.",
    budget: "Round 1/3 · Queries 1/6 · Dedup cache active",
  },
  {
    id: 2,
    tagEn: "Stage 2 · Policy & Coverage",
    tagVi: "Bước 2 · Lọc & Độ phủ",
    status: "warning" as const,
    titleEn: "Candidate Policy (ACCEPT/WEAK/REJECT) + Missing Operand Audit",
    titleVi: "Bộ lọc Chính sách (ACCEPT/WEAK/REJECT) + Kiểm toán hạng thiếu",
    detailEn: "Hard rejections (wrong entity/period/basis/contradiction) override dense similarity. Coverage analyzer spots missing D&A operand and checks remaining budget + SHA-256 query signature before looping.",
    detailVi: "Lệnh loại cứng (sai công ty/kỳ/phạm vi/mâu thuẫn) không thể bị điểm vector cao vượt qua. Bộ phân tích độ phủ phát hiện thiếu Khấu hao D&A, kiểm ngân sách và chữ ký SHA-256 trước khi quay vòng.",
    budget: "Decision: LOOP_BACK · Fingerprint unique ✓",
  },
  {
    id: 3,
    tagEn: "Stage 3 · Gap Recovery",
    tagVi: "Bước 3 · Truy vấn bù",
    status: "accent" as const,
    titleEn: "Targeted table query, FTS5 expansion (local adaptive), or on-demand EDGAR/HOSE fetch",
    titleVi: "Phát truy vấn chuyên biệt cho bảng, mở rộng FTS5 cục bộ hoặc tự kéo EDGAR/HOSE",
    detailEn: "On RESEARCH, table_worker issues a table-specific query (or retries OSError). Local adaptive policies expand once to SQLite FTS5, then MiniLM rescores up to 8 pairs (adaptive) or 4 pairs (adaptive_v2). Progress requires fewer missing/conflicted slots — a new chunk alone does not count.",
    detailVi: "Ở luồng RESEARCH, table_worker phát truy vấn nhắm thẳng bảng LCTT. Chính sách cục bộ mở rộng 1 lần sang SQLite FTS5 rồi MiniLM chấm lại 8 cặp (adaptive) hoặc 4 cặp (adaptive_v2). Chỉ tính là tiến triển khi giảm số toán hạng thiếu/xung đột — thêm đoạn văn đơn thuần không được tính.",
    budget: "Round 2/3 · Queries 2/6 · Coverage progress ✓",
  },
  {
    id: 4,
    tagEn: "Stage 4 · Recovery & Gate",
    tagVi: "Bước 4 · Phục hồi & Cổng đóng",
    status: "positive" as const,
    titleEn: "Optional Evidence-Gated Reader / Offline Recovery -> Fail-Closed Verifier",
    titleVi: "Đọc bù khóa bằng chứng / Phục hồi ngoại tuyến (tùy chọn) -> Cổng Fail-Closed",
    detailEn: "If all operands bind -> Python Decimal & Claim Verifier (<=1 budgeted math recheck, 0 extra calls) -> VERIFIED. If unresolved and configured, Evidence-Gated Reader (isolated ledger) or Single-Pass Offline Recovery checks remaining gaps; otherwise NO_PROGRESS emits honest PARTIAL or ABSTAIN.",
    detailVi: "Đủ toán hạng -> Python Decimal & Claim Verifier (<=1 lượt kiểm lại số học, 0 gọi thêm) -> VERIFIED. Nếu còn thiếu và bật phục hồi, bộ đọc khóa bằng chứng (sổ cô lập) hoặc phục hồi ngoại tuyến 1 lượt kiểm tra lại; nếu vẫn thiếu, NO_PROGRESS trả PARTIAL/ABSTAIN trung thực.",
    budget: "StopReason: EVIDENCE_SUFFICIENT | NO_PROGRESS",
  },
];

export function ArchitectureExplorer({
  lang,
  onNavigate,
}: {
  lang: Lang;
  onNavigate: (r: string) => void;
}) {
  const isVi = lang === "vi";
  const [lens, setLens] = useState<ArchLens>("topology");
  const [traceKey, setTraceKey] = useState<TraceKey>("adaptive_loop");
  const [traceStep, setTraceStep] = useState(4);
  const [playing, setPlaying] = useState(true);
  const [selectedNodeId, setSelectedNodeId] = useState<string>("ledger_loop");
  const [loopSimStep, setLoopSimStep] = useState(1);
  const [copiedMcp, setCopiedMcp] = useState(false);

  const activeTrace = TOPOLOGY_TRACES[traceKey];
  const activeNode = TOPOLOGY_NODES.find((n) => n.id === selectedNodeId) || TOPOLOGY_NODES[6];

  useEffect(() => {
    if (!playing || lens !== "topology") return;
    const id = window.setInterval(() => {
      setTraceStep((s) => {
        const next = (s + 1) % activeTrace.nodes.length;
        setSelectedNodeId(activeTrace.nodes[next]);
        return next;
      });
    }, 1600);
    return () => window.clearInterval(id);
  }, [playing, lens, activeTrace]);

  const activeSet = new Set(activeTrace.nodes.slice(0, traceStep + 1));
  const currentTraceNodeId = activeTrace.nodes[traceStep];

  const toneStroke = (tone: ArchNodeSpec["tone"], isActive: boolean, isCurrent: boolean) => {
    if (isCurrent) return "var(--brand-accent)";
    if (isActive) {
      if (tone === "positive") return "var(--positive)";
      if (tone === "warning") return "var(--warning)";
      return "var(--brand-accent)";
    }
    return "var(--border-strong)";
  };

  const toneFill = (tone: ArchNodeSpec["tone"], isSelected: boolean, isCurrent: boolean) => {
    if (isSelected || isCurrent) {
      if (tone === "positive") return "var(--positive-bg)";
      if (tone === "warning") return "var(--warning-bg)";
      return "var(--brand-subtle)";
    }
    return "var(--bg-surface)";
  };

  const mcpSnippet = `{
  "mcpServers": {
    "fisco-sec": {
      "command": "uv",
      "args": ["--directory", "/path/to/fisco", "run", "--locked", "--extra", "mcp", "python", "-m", "scripts.run_sec_mcp"],
      "env": { "SEC_USER_AGENT": "FiSco Research your-email@example.com" }
    }
  }
}`;

  const lensOptions: { value: ArchLens; label: string; icon: React.ReactNode }[] = [
    { value: "topology", label: isVi ? "1. Tổng thể & LangGraph" : "1. Topology & LangGraph", icon: <GitBranch className="w-3.5 h-3.5" /> },
    { value: "retrieval", label: isVi ? "2. Tìm kiếm lai & Phục hồi" : "2. Hybrid Retrieval & Recovery", icon: <RefreshCw className="w-3.5 h-3.5" /> },
    { value: "sec_live", label: isVi ? "3. Live SEC & Pilot API" : "3. Live SEC & Pilot API", icon: <Globe className="w-3.5 h-3.5" /> },
    { value: "vn_ocr", label: isVi ? "4. Việt Nam VAS & OCR v5" : "4. Vietnam VAS & OCR v5", icon: <ScanText className="w-3.5 h-3.5" /> },
    { value: "boundaries", label: isVi ? "5. Vùng tin cậy bảo mật" : "5. Trust Boundaries", icon: <Lock className="w-3.5 h-3.5" /> },
    { value: "mcp", label: isVi ? "6. MCP Server (10 Công cụ)" : "6. MCP Server (10 Tools)", icon: <Terminal className="w-3.5 h-3.5" /> },
  ];

  return (
    <div className="max-w-[1320px] mx-auto px-6 pt-10 pb-8 space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-[840px] space-y-2.5">
          <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded-full fisco-metallic-seal text-[11px] font-semibold tracking-[0.04em]">
            <Layers className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
            {isVi ? "Kiến trúc hệ thống đầy đủ · 6 bản vẽ tương tác" : "Full system architecture · 6 interactive blueprints"}
          </div>
          <h1 className="font-editorial text-[38px] font-bold tracking-[-0.025em] text-[var(--ink-primary)] leading-[1.12]">
            {isVi
              ? "Định tuyến LangGraph, Tìm kiếm lai PostgreSQL 17, Phục hồi 2 tầng, Live SEC/HOSE & OCR ngoại tuyến"
              : "LangGraph Routing, PostgreSQL 17 Hybrid Search, Two-Stage Recovery, Live SEC/HOSE & Offline OCR"}
          </h1>
          <p className="text-[15.5px] text-[var(--ink-secondary)] leading-relaxed max-w-[780px]">
            {isVi
              ? "Khám phá chính xác từng cơ chế vận hành trong lõi FiSco: 2 đồ thị LangGraph có trần ngân sách cứng, gộp song song độc lập thứ tự, tìm kiếm lai pgvector HNSW + GIN tsvector + RRF, phục hồi bằng chứng trước/sau quyết định, tách biệt Workspace cá nhân & Enterprise Pilot, OCR ngoại tuyến và 10 công cụ MCP."
              : "Inspect every verified execution path inside FiSco: two compiled LangGraph workflows with hard route budgets, order-independent parallel merge, PostgreSQL 17 pgvector HNSW + GIN FTS + RRF, pre- and post-decision evidence recovery, Single-User vs. Enterprise Pilot surfaces, offline PaddleOCR v5, and the 10-tool MCP server."}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => onNavigate("/workspace/documents")}>
            <Upload className="w-3.5 h-3.5" />
            {isVi ? "Thử tải PDF / Ảnh OCR" : "Try PDF / Photo OCR"}
          </Button>
          <Button variant="primary" size="sm" onClick={() => onNavigate("/workspace/research")}>
            {isVi ? "Mở Workspace chạy thử" : "Test in Workspace"} <ArrowRight className="w-3.5 h-3.5" />
          </Button>
        </div>
      </div>

      {/* Gliding 6-Lens Architectural Navigation */}
      <SegmentedPill
        ariaLabel={isVi ? "Chọn góc nhìn kiến trúc" : "Select architecture blueprint"}
        options={lensOptions}
        value={lens}
        onChange={setLens}
        size="sm"
        wrap
        className="w-full"
      />

      <AnimatedSwap swapKey={lens} direction="y">
        {/* ========================= LENS 1: FULL END-TO-END & LANGGRAPH ROUTING ========================= */}
        {lens === "topology" && (
          <div className="space-y-5">
            {/* Trace Controls */}
            <Panel className="p-3.5 flex items-center justify-between gap-3 flex-wrap">
              <div className="flex items-center gap-2.5 flex-wrap">
                <span className="text-xs font-semibold text-[var(--ink-muted)]">
                  {isVi ? "Mô phỏng luồng thật:" : "Live trace:"}
                </span>
                <SegmentedPill
                  ariaLabel={isVi ? "Chọn kịch bản mô phỏng" : "Select trace scenario"}
                  size="xs"
                  wrap
                  value={traceKey}
                  onChange={(k) => {
                    setTraceKey(k);
                    setTraceStep(0);
                    setSelectedNodeId(TOPOLOGY_TRACES[k].nodes[0]);
                    setPlaying(true);
                  }}
                  options={(Object.keys(TOPOLOGY_TRACES) as TraceKey[]).map((k) => ({
                    value: k,
                    label: isVi ? TOPOLOGY_TRACES[k].labelVi : TOPOLOGY_TRACES[k].labelEn,
                  }))}
                />
              </div>
              <div className="flex items-center gap-2">
                <Button variant={playing ? "secondary" : "accent"} size="sm" onClick={() => setPlaying((v) => !v)}>
                  {playing ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                  {playing ? (isVi ? "Tạm dừng" : "Pause") : (isVi ? "Chạy luồng" : "Play trace")}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    setPlaying(false);
                    const next = (traceStep + 1) % activeTrace.nodes.length;
                    setTraceStep(next);
                    setSelectedNodeId(activeTrace.nodes[next]);
                  }}
                >
                  {isVi ? "Bước tiếp" : "Step"} ({traceStep + 1}/{activeTrace.nodes.length})
                </Button>
              </div>
            </Panel>

            <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
              {/* Wide Interactive SVG Topology */}
              <Panel className="xl:col-span-8 p-4 space-y-3">
                <div className="flex items-center justify-between gap-3 flex-wrap text-xs px-1">
                  <p className="text-[var(--ink-secondary)] m-0 leading-relaxed flex-1">
                    <strong className="text-[var(--ink-primary)]">{isVi ? "Diễn biến: " : "Trace: "}</strong>
                    {isVi ? activeTrace.summaryVi : activeTrace.summaryEn}
                  </p>
                  <span className="font-mono-code text-[11px] px-2 py-0.5 rounded bg-[var(--bg-subtle)] text-[var(--ink-muted)] shrink-0">
                    {isVi ? "Bấm từng khối để xem hợp đồng kỹ thuật" : "Click any module to inspect contract"}
                  </span>
                </div>

                <svg viewBox="0 0 1190 828" className="w-full h-auto block select-none" role="img" aria-label="FiSco end-to-end architecture diagram">
                  <defs>
                    <marker id="arr-muted" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                      <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--border-strong)" />
                    </marker>
                    <marker id="arr-active" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                      <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--brand-accent)" />
                    </marker>
                    <marker id="arr-loop" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                      <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--warning)" />
                    </marker>
                  </defs>

                  <rect x="14" y="10" width="1022" height="96" rx="12" fill="var(--bg-subtle)" fillOpacity="0.48" />
                  <rect x="14" y="114" width="1022" height="224" rx="12" fill="var(--bg-subtle)" fillOpacity="0.34" />
                  <rect x="14" y="348" width="1022" height="120" rx="12" fill="var(--bg-subtle)" fillOpacity="0.44" />
                  <rect x="14" y="476" width="1022" height="118" rx="12" fill="var(--warning-bg)" fillOpacity="0.4" stroke="var(--warning-border)" strokeDasharray="4 4" />
                  <rect x="14" y="604" width="1022" height="212" rx="12" fill="var(--bg-subtle)" fillOpacity="0.36" />

                  <text x="28" y="26" fontSize="10" fontWeight="700" fill="var(--ink-muted)" letterSpacing="0.06em">PLANE 1 · FASTAPI DUAL SURFACES &amp; 10-TOOL MCP</text>
                  <text x="28" y="131" fontSize="10" fontWeight="700" fill="var(--ink-muted)" letterSpacing="0.06em">PLANE 2 · TWO LANGGRAPH WORKFLOWS (COMPLEXITYROUTER + SPECIALISTRESEARCHGRAPH)</text>
                  <text x="28" y="366" fontSize="10" fontWeight="700" fill="var(--ink-muted)" letterSpacing="0.06em">PLANE 3 · POSTGRESQL 17 HYBRID, LIVE EDGAR &amp; VIETNAM VAS / PADDLEOCR V5</text>
                  <text x="28" y="494" fontSize="10" fontWeight="700" fill="var(--warning)" letterSpacing="0.06em">PLANE 4 · REQUEST-SCOPED EVIDENCE LEDGER, CANDIDATE POLICY &amp; RECOVERY</text>
                  <text x="28" y="622" fontSize="10" fontWeight="700" fill="var(--ink-muted)" letterSpacing="0.06em">PLANE 5–6 · PYTHON DECIMAL MATH, OPTIONAL BOUNDED LLM &amp; FAIL-CLOSED RELEASE GATE</text>

                  {[
                    { d: "M 525 96 L 525 138", a: "surfaces", b: "router" },
                    { d: "M 340 212 L 162 246", a: "router", b: "fast_lane" },
                    { d: "M 525 212 L 525 246", a: "router", b: "research_lane" },
                    { d: "M 720 212 L 900 246", a: "router", b: "unsupported_lane" },
                    { d: "M 162 324 L 162 376", a: "fast_lane", b: "sec_plane" },
                    { d: "M 440 324 L 330 376", a: "research_lane", b: "sec_plane" },
                    { d: "M 620 324 L 740 376", a: "research_lane", b: "vn_plane" },
                    { d: "M 273 456 L 350 502", a: "sec_plane", b: "ledger_loop" },
                    { d: "M 776 456 L 700 502", a: "vn_plane", b: "ledger_loop" },
                    { d: "M 350 582 L 273 630", a: "ledger_loop", b: "decimal_engine" },
                    { d: "M 700 582 L 776 630", a: "ledger_loop", b: "llm_writer" },
                    { d: "M 525 582 L 525 732", a: "ledger_loop", b: "verifier" },
                    { d: "M 273 706 L 390 734", a: "decimal_engine", b: "verifier" },
                    { d: "M 776 706 L 660 734", a: "llm_writer", b: "verifier" },
                  ].map((edge, idx) => {
                    const active = activeSet.has(edge.a) && activeSet.has(edge.b);
                    return (
                      <path
                        key={idx}
                        d={edge.d}
                        fill="none"
                        stroke={active ? "var(--brand-accent)" : "var(--border-strong)"}
                        strokeWidth={active ? 2.4 : 1.5}
                        markerEnd={active ? "url(#arr-active)" : "url(#arr-muted)"}
                        className={active ? "fisco-arch-edge-flow" : ""}
                      />
                    );
                  })}

                  {/* Adaptive Gap-Recovery Feedback Loop */}
                  <path
                    d="M 970 543 L 1110 543 L 1110 226 L 670 226 L 670 246"
                    fill="none"
                    stroke="var(--warning)"
                    strokeWidth={activeTrace.highlightLoop && activeSet.has("ledger_loop") ? 2.8 : 1.8}
                    strokeDasharray="6 5"
                    markerEnd="url(#arr-loop)"
                    className={activeTrace.highlightLoop && activeSet.has("ledger_loop") ? "fisco-arch-edge-flow" : ""}
                  />
                  <rect x="1046" y="384" width="132" height="58" rx="9" fill="var(--warning-bg)" stroke="var(--warning-border)" strokeWidth="1.5" />
                  <text x="1112" y="405" textAnchor="middle" fontSize="10.5" fontWeight="700" fill="var(--warning)">
                    {isVi ? "Thiếu / Xung đột?" : "Missing / Conflict?"}
                  </text>
                  <text x="1112" y="421" textAnchor="middle" fontSize="9.5" fill="var(--ink-secondary)">
                    {isVi ? "Bù trong ngân sách" : "Bounded recovery"}
                  </text>
                  <text x="1112" y="434" textAnchor="middle" fontSize="9" fontFamily="monospace" fill="var(--ink-muted)">
                    SHA-256 dedup
                  </text>

                  {TOPOLOGY_NODES.map((n) => {
                    const isActive = activeSet.has(n.id);
                    const isCurrent = currentTraceNodeId === n.id;
                    const isSelected = selectedNodeId === n.id;
                    const stepIdx = activeTrace.nodes.indexOf(n.id);
                    return (
                      <g
                        key={n.id}
                        onClick={() => {
                          setPlaying(false);
                          setSelectedNodeId(n.id);
                        }}
                        className="cursor-pointer"
                      >
                        <rect
                          x={n.x}
                          y={n.y}
                          width={n.w}
                          height={n.h}
                          rx="10"
                          fill={toneFill(n.tone, isSelected, isCurrent)}
                          stroke={toneStroke(n.tone, isActive, isCurrent)}
                          strokeWidth={isCurrent || isSelected ? 2.4 : 1.25}
                        />
                        <text x={n.x + 14} y={n.y + 24} fontSize="13" fontWeight="700" fill="var(--ink-primary)">
                          {isVi ? n.titleVi : n.titleEn}
                        </text>
                        <text x={n.x + 14} y={n.y + 44} fontSize="10.5" fill="var(--ink-secondary)">
                          {isVi ? n.subVi : n.subEn}
                        </text>
                        {n.h >= 70 && (
                          <text x={n.x + 14} y={n.y + 62} fontSize="9.5" fontFamily="monospace" fill="var(--ink-muted)">
                            {n.cost}
                          </text>
                        )}
                        {stepIdx >= 0 && (
                          <g transform={`translate(${n.x + n.w - 22}, ${n.y + 18})`}>
                            <circle r="10" fill={isCurrent ? "var(--brand-accent)" : isActive ? "var(--brand-primary)" : "var(--bg-subtle)"} stroke="var(--border-strong)" strokeWidth="1" />
                            <text textAnchor="middle" y="3.5" fontSize="10" fontWeight="700" fill={isCurrent || isActive ? "#ffffff" : "var(--ink-muted)"}>
                              {stepIdx + 1}
                            </text>
                          </g>
                        )}
                      </g>
                    );
                  })}
                </svg>
              </Panel>

              {/* Right Module Contract Inspector with Smooth Animated Swap */}
              <Panel className="xl:col-span-4 p-5 sticky top-20">
                <AnimatedSwap swapKey={activeNode.id} direction="y" className="space-y-4">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <Badge tone={activeNode.tone === "positive" ? "positive" : activeNode.tone === "warning" ? "warning" : "brand"}>
                      {isVi ? activeNode.layerVi : activeNode.layerEn}
                    </Badge>
                    <span className="text-[11px] font-mono-code px-2 py-0.5 rounded bg-[var(--bg-subtle)] text-[var(--ink-secondary)]">
                      {activeNode.cost}
                    </span>
                  </div>
                  <h2 className="text-lg font-bold text-[var(--ink-primary)] leading-snug">
                    {isVi ? activeNode.titleVi : activeNode.titleEn}
                  </h2>
                  <div className="px-3 py-2 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] font-mono-code text-[11px] text-[var(--brand-accent)] break-words">
                    {activeNode.modules}
                  </div>
                  <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">
                    {isVi ? activeNode.summaryVi : activeNode.summaryEn}
                  </p>

                  <div className="p-3.5 rounded-[10px] bg-[var(--positive-bg)]/60 border border-[var(--positive-border)] space-y-1">
                    <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--positive)] flex items-center gap-1.5">
                      <ShieldCheck className="w-3.5 h-3.5" />
                      {isVi ? "Cam kết & Chốt chặn kỹ thuật" : "Engineering Guarantee"}
                    </div>
                    <p className="text-xs text-[var(--ink-primary)] leading-relaxed m-0">
                      {isVi ? activeNode.guaranteeVi : activeNode.guaranteeEn}
                    </p>
                  </div>

                  <div className="space-y-2.5 pt-2 border-t border-[var(--border-default)] text-xs">
                    <div>
                      <div className="font-bold uppercase tracking-wider text-[10.5px] text-[var(--ink-muted)] mb-0.5">
                        {isVi ? "Đầu vào" : "Inputs"}
                      </div>
                      <div className="text-[var(--ink-primary)] leading-relaxed">{isVi ? activeNode.inputsVi : activeNode.inputsEn}</div>
                    </div>
                    <div>
                      <div className="font-bold uppercase tracking-wider text-[10.5px] text-[var(--ink-muted)] mb-0.5">
                        {isVi ? "Đầu ra" : "Outputs"}
                      </div>
                      <div className="text-[var(--ink-primary)] leading-relaxed">{isVi ? activeNode.outputsVi : activeNode.outputsEn}</div>
                    </div>
                  </div>

                  <div className="pt-2 flex flex-wrap gap-2">
                    <Button variant="primary" size="sm" onClick={() => onNavigate(activeNode.targetRoute)}>
                      {isVi ? "Xem màn hình liên quan" : "Open related view"} <ArrowRight className="w-3.5 h-3.5" />
                    </Button>
                    <Button variant="secondary" size="sm" onClick={() => setLens("retrieval")}>
                      {isVi ? "Xem vòng lặp Retrieval" : "Inspect Retrieval Loop"}
                    </Button>
                  </div>
                </AnimatedSwap>
              </Panel>
            </div>

            {/* Exact LangGraph Route Budget Matrix */}
            <Panel className="p-5 space-y-4">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div>
                  <h2 className="text-base font-bold text-[var(--ink-primary)]">
                    {isVi ? "Trần ngân sách định tuyến LangGraph (Route Budgets)" : "LangGraph Hard Route Budgets (Frozen SEC Workflows)"}
                  </h2>
                  <p className="text-xs text-[var(--ink-secondary)] mt-0.5">
                    {isVi
                      ? "Định tuyến xác định trước khi chạy: chỉ luồng Frozen SEC dùng 2 đồ thị LangGraph; Live SEC và Vietnam VAS chạy trình cung cấp chuyên biệt riêng."
                      : "Ceilings are locked before execution starts. Only frozen SEC uses the two LangGraph StateGraphs; Live SEC and Vietnam VAS run dedicated market providers."}
                  </p>
                </div>
                <Badge tone="neutral">src/agent/complexity_router.py</Badge>
              </div>
              <div className="overflow-x-auto rounded-[9px] border border-[var(--border-default)]">
                <table className="w-full text-xs border-collapse">
                  <thead>
                    <tr className="bg-[var(--bg-subtle)] text-[11px] uppercase tracking-wider text-[var(--ink-muted)] border-b border-[var(--border-default)]">
                      <th className="py-2.5 px-3.5 text-left font-semibold">{isVi ? "Tuyến" : "Route"}</th>
                      <th className="py-2.5 px-3 text-right font-semibold">{isVi ? "Bước đồ thị" : "Graph steps"}</th>
                      <th className="py-2.5 px-3 text-right font-semibold">{isVi ? "Truy xuất" : "Retrieval"}</th>
                      <th className="py-2.5 px-3 text-right font-semibold">{isVi ? "Công cụ" : "Tools"}</th>
                      <th className="py-2.5 px-3 text-right font-semibold">{isVi ? "Mô hình" : "Models"}</th>
                      <th className="py-2.5 px-3 text-right font-semibold">{isVi ? "Song song" : "Concurrency"}</th>
                      <th className="py-2.5 px-3.5 text-left font-semibold">{isVi ? "Trường hợp áp dụng" : "When selected"}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-default)]">
                    {ROUTE_BUDGETS.map((rb) => (
                      <tr key={rb.route} className="hover:bg-[var(--bg-hover)]/60 transition-colors">
                        <td className="py-3 px-3.5"><Badge tone={rb.tone}>{rb.route}</Badge></td>
                        <td className="py-3 px-3 text-right font-mono-code tabular-nums font-semibold">{rb.steps}</td>
                        <td className="py-3 px-3 text-right font-mono-code tabular-nums">{rb.retrieval}</td>
                        <td className="py-3 px-3 text-right font-mono-code tabular-nums">{rb.tools}</td>
                        <td className="py-3 px-3 text-right font-mono-code tabular-nums">{rb.models}</td>
                        <td className="py-3 px-3 text-right font-mono-code tabular-nums font-semibold">{rb.concurrency}</td>
                        <td className="py-3 px-3.5 text-[var(--ink-secondary)] leading-relaxed">
                          <div>{isVi ? rb.useVi : rb.useEn}</div>
                          <div className="font-mono-code text-[10.5px] text-[var(--ink-muted)] mt-0.5">{rb.contract}</div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
          </div>
        )}

        {/* ========================= LENS 2: HYBRID RETRIEVAL & TWO-STAGE EVIDENCE RECOVERY ========================= */}
        {lens === "retrieval" && (
          <div className="space-y-6">
            <Panel className="p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <Badge tone="brand">postgres_retriever.py · frozen_dense.py · adaptive_retrieval.py · offline_recovery.py</Badge>
                  <h2 className="text-xl font-bold mt-2">
                    {isVi
                      ? "Tìm kiếm lai PostgreSQL 17 (pgvector + GIN + RRF) & Phục hồi bằng chứng Hai tầng"
                      : "PostgreSQL 17 Hybrid Retrieval (pgvector + GIN + RRF) & Two-Stage Evidence Recovery"}
                  </h2>
                  <p className="text-sm text-[var(--ink-secondary)] mt-1 max-w-[840px]">
                    {isVi
                      ? "Mặc định kết hợp vector 768 chiều (Nomic HNSW cosine <=>) và tìm kiếm toàn văn PostgreSQL GIN tsvector qua công thức Reciprocal Rank Fusion 1/(60+rank) kèm tùy chọn MiniLM top-12. Khác với RAG một lượt, FiSco kiểm độ phủ từng toán hạng và chỉ phục hồi trong giới hạn ngân sách."
                      : "Combines 768-dim Nomic pgvector HNSW cosine distance (<=>) with PostgreSQL GIN tsvector lexical search via Reciprocal Rank Fusion 1/(60+rank) and optional top-12 MiniLM cross-encoder reranking. Coverage checks separate pre-decision bounded retries from optional post-decision recovery."}
                  </p>
                </div>
                <div className="flex flex-wrap gap-1.5 text-[11px] font-mono-code">
                  <span className="px-2.5 py-1 rounded bg-[var(--bg-subtle)] border border-[var(--border-default)]">RRF: 1/(60+rank)</span>
                  <span className="px-2.5 py-1 rounded bg-[var(--bg-subtle)] border border-[var(--border-default)]">Rerank ≤ 12</span>
                  <span className="px-2.5 py-1 rounded bg-[var(--bg-subtle)] border border-[var(--border-default)]">Eval loop: 3r / 6q / 16k</span>
                </div>
              </div>

              <svg viewBox="0 0 1120 470" className="w-full h-auto block select-none" role="img" aria-label="Hybrid retrieval and evidence sufficiency loop">
                <defs>
                  <marker id="r-arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--brand-accent)" />
                  </marker>
                  <marker id="r-warn" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--warning)" />
                  </marker>
                  <marker id="r-pos" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--positive)" />
                  </marker>
                </defs>

                <rect x="20" y="96" width="185" height="128" rx="10" fill="var(--bg-surface)" stroke="var(--brand-accent)" strokeWidth="2" />
                <text x="34" y="122" fontSize="12" fontWeight="700" fill="var(--ink-primary)">1. {isVi ? "Lọc phạm vi & Chuẩn hóa" : "Scope & Query Prep"}</text>
                <text x="34" y="143" fontSize="10.5" fill="var(--ink-secondary)">• {isVi ? "Khóa doc_id, thị trường" : "Lock doc_id & market"}</text>
                <text x="34" y="161" fontSize="10.5" fill="var(--ink-secondary)">• {isVi ? "Khóa published <= cutoff" : "Enforce cutoff date"}</text>
                <text x="34" y="179" fontSize="10.5" fill="var(--ink-secondary)">• {isVi ? "Cache (query, scope, k)" : "Cache (query, scope, k)"}</text>
                <text x="34" y="203" fontSize="9.5" fontFamily="monospace" fill="var(--brand-accent)">SHA-256 signature</text>

                <rect x="242" y="24" width="236" height="74" rx="9" fill="var(--brand-subtle)" stroke="var(--brand-accent)" strokeWidth="1.5" />
                <text x="256" y="48" fontSize="11.5" fontWeight="700" fill="var(--ink-primary)">2A. Lexical (PG GIN / SQLite FTS5)</text>
                <text x="256" y="68" fontSize="10" fill="var(--ink-secondary)">websearch_to_tsquery + ts_rank_cd / BM25</text>

                <rect x="242" y="120" width="236" height="74" rx="9" fill="var(--brand-subtle)" stroke="var(--brand-accent)" strokeWidth="1.5" />
                <text x="256" y="144" fontSize="11.5" fontWeight="700" fill="var(--ink-primary)">2B. Dense Vector (Nomic 768d / E5)</text>
                <text x="256" y="164" fontSize="10" fill="var(--ink-secondary)">pgvector HNSW cosine &lt;=&gt; (fallback JSON)</text>

                <rect x="242" y="216" width="236" height="74" rx="9" fill="var(--positive-bg)" stroke="var(--positive)" strokeWidth="1.5" />
                <text x="256" y="240" fontSize="11.5" fontWeight="700" fill="var(--ink-primary)">2C. Statement &amp; Cell Ranker</text>
                <text x="256" y="260" fontSize="10" fill="var(--ink-secondary)">{isVi ? "Ưu tiên trang BCTC & bảng thuyết minh" : "Prioritizes statement pages & note tables"}</text>

                <rect x="514" y="96" width="218" height="128" rx="10" fill="var(--bg-surface)" stroke="var(--border-strong)" strokeWidth="1.8" />
                <text x="528" y="122" fontSize="12" fontWeight="700" fill="var(--ink-primary)">3. RRF + MiniLM + Ledger</text>
                <text x="528" y="143" fontSize="10.5" fill="var(--ink-secondary)">• RRF: 1 / (60 + rank)</text>
                <text x="528" y="161" fontSize="10.5" fill="var(--ink-secondary)">• {isVi ? "Tùy chọn MiniLM top-12" : "Optional MiniLM <= 12"}</text>
                <text x="528" y="179" fontSize="10.5" fill="var(--ink-secondary)">• {isVi ? "Lọc cứng ACCEPT / REJECT" : "Policy: ACCEPT / REJECT"}</text>
                <text x="528" y="203" fontSize="9.5" fontFamily="monospace" fill="var(--ink-muted)">immutable content hash</text>

                <rect x="768" y="88" width="184" height="144" rx="12" fill="var(--warning-bg)" stroke="var(--warning)" strokeWidth="2.2" />
                <text x="860" y="116" textAnchor="middle" fontSize="12" fontWeight="700" fill="var(--warning)">4. {isVi ? "Đủ bằng chứng?" : "Sufficient?"}</text>
                <text x="860" y="138" textAnchor="middle" fontSize="10.5" fill="var(--ink-primary)">EvidenceCoverage</text>
                <text x="860" y="158" textAnchor="middle" fontSize="10" fill="var(--ink-secondary)">entity · metric · period</text>
                <text x="860" y="175" textAnchor="middle" fontSize="10" fill="var(--ink-secondary)">unit · scope · conflicts</text>
                <text x="860" y="192" textAnchor="middle" fontSize="10" fill="var(--ink-secondary)">operation_gaps</text>
                <text x="860" y="216" textAnchor="middle" fontSize="9.5" fontWeight="700" fill="var(--warning)">_has_coverage_progress()</text>

                <rect x="984" y="42" width="120" height="92" rx="10" fill="var(--positive-bg)" stroke="var(--positive)" strokeWidth="2" />
                <text x="1044" y="68" textAnchor="middle" fontSize="11.5" fontWeight="700" fill="var(--positive)">{isVi ? "ĐỦ (PASS)" : "PASS"}</text>
                <text x="1044" y="88" textAnchor="middle" fontSize="10" fill="var(--ink-primary)">Python Decimal</text>
                <text x="1044" y="104" textAnchor="middle" fontSize="10" fill="var(--ink-secondary)">+ Claim Verifier</text>
                <text x="1044" y="122" textAnchor="middle" fontSize="9.5" fontWeight="700" fill="var(--positive)">VERIFIED</text>

                <rect x="984" y="182" width="120" height="92" rx="10" fill="var(--bg-subtle)" stroke="var(--border-strong)" strokeWidth="1.8" />
                <text x="1044" y="208" textAnchor="middle" fontSize="11" fontWeight="700" fill="var(--ink-primary)">{isVi ? "DỪNG AN TOÀN" : "SAFE STOP"}</text>
                <text x="1044" y="227" textAnchor="middle" fontSize="9.5" fill="var(--ink-secondary)">NO_PROGRESS</text>
                <text x="1044" y="242" textAnchor="middle" fontSize="9.5" fill="var(--ink-secondary)">or Budget Cap</text>
                <text x="1044" y="261" textAnchor="middle" fontSize="9.5" fontWeight="700" fill="var(--warning)">PARTIAL / ABSTAIN</text>

                <rect x="242" y="344" width="626" height="98" rx="12" fill="var(--warning-bg)" fillOpacity="0.62" stroke="var(--warning)" strokeWidth="2" strokeDasharray="5 4" />
                <text x="262" y="370" fontSize="12" fontWeight="700" fill="var(--warning)">
                  5. {isVi ? "PHỤC HỒI BẰNG CHỨNG 2 TẦNG (TRƯỚC & SAU QUYẾT ĐỊNH)" : "TWO-STAGE BOUNDED RECOVERY (BEFORE & AFTER FIRST DECISION)"}
                </text>
                <text x="262" y="392" fontSize="10.5" fill="var(--ink-primary)">
                  {isVi
                    ? "• Trước quyết định: table_worker thử lại bảng thiếu, hoặc adaptive cục bộ mở rộng FTS5 -> MiniLM (8/4 cặp)."
                    : "• Before decision: table_worker follow-up table query, or local adaptive FTS5 expansion -> MiniLM (8/4 pairs)."}
                </text>
                <text x="262" y="412" fontSize="10.5" fill="var(--ink-secondary)">
                  {isVi
                    ? "• Sau quyết định (khi bật): (1) Evidence-Gated Reader (sổ cô lập, <=2 vòng) -> (2) Offline Recovery 1 lượt."
                    : "• After decision (when enabled): (1) Evidence-Gated LLM Reader (isolated ledger, <=2r) -> (2) Single-Pass Offline Recovery."}
                </text>

                <path d="M 205 130 L 240 62" fill="none" stroke="var(--brand-accent)" strokeWidth="2" markerEnd="url(#r-arr)" />
                <path d="M 205 158 L 240 158" fill="none" stroke="var(--brand-accent)" strokeWidth="2" markerEnd="url(#r-arr)" className="fisco-arch-edge-flow" />
                <path d="M 205 186 L 240 250" fill="none" stroke="var(--brand-accent)" strokeWidth="2" markerEnd="url(#r-arr)" />

                <path d="M 478 62 L 518 128" fill="none" stroke="var(--brand-accent)" strokeWidth="2" markerEnd="url(#r-arr)" />
                <path d="M 478 158 L 518 158" fill="none" stroke="var(--brand-accent)" strokeWidth="2" markerEnd="url(#r-arr)" className="fisco-arch-edge-flow" />
                <path d="M 478 252 L 518 188" fill="none" stroke="var(--brand-accent)" strokeWidth="2" markerEnd="url(#r-arr)" />

                <path d="M 726 158 L 766 158" fill="none" stroke="var(--brand-accent)" strokeWidth="2.2" markerEnd="url(#r-arr)" className="fisco-arch-edge-flow" />
                <path d="M 952 124 L 982 92" fill="none" stroke="var(--positive)" strokeWidth="2.2" markerEnd="url(#r-pos)" />
                <path d="M 952 192 L 982 224" fill="none" stroke="var(--warning)" strokeWidth="2" markerEnd="url(#r-warn)" />

                <path d="M 860 232 L 860 342" fill="none" stroke="var(--warning)" strokeWidth="2.4" markerEnd="url(#r-warn)" className="fisco-arch-edge-flow" />
                <path d="M 242 392 L 112 392 L 112 226" fill="none" stroke="var(--warning)" strokeWidth="2.4" markerEnd="url(#r-warn)" className="fisco-arch-edge-flow" />
              </svg>
            </Panel>

            {/* Interactive Selectable Step Cards */}
            <Panel className="p-5 space-y-4">
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div>
                  <h3 className="text-base font-bold">
                    {isVi ? "Chọn từng chặng truy xuất & phục hồi để xem cơ chế dừng an toàn" : "Inspect Each Retrieval & Recovery Stage"}
                  </h3>
                  <p className="text-xs text-[var(--ink-muted)] mt-0.5">
                    {isVi ? "Mọi bước đều tuân thủ trần tài nguyên và dấu vân tay SHA-256 chống lặp vô hạn." : "Every stage enforces hard resource caps and SHA-256 query deduplication."}
                  </p>
                </div>
                <SegmentedPill
                  ariaLabel={isVi ? "Chọn bước phục hồi" : "Select recovery stage"}
                  size="xs"
                  value={String(loopSimStep)}
                  onChange={(v) => setLoopSimStep(Number(v))}
                  options={LOOP_SIM_STEPS.map((st) => ({
                    value: String(st.id),
                    label: isVi ? `Bước ${st.id}` : `Stage ${st.id}`,
                  }))}
                />
              </div>

              <LayoutGroup id="retrieval-loop-boxes">
                <div role="radiogroup" aria-label={isVi ? "Các bước phục hồi bằng chứng" : "Evidence recovery stages"} className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3.5">
                  {LOOP_SIM_STEPS.map((st) => {
                    const active = loopSimStep === st.id;
                    return (
                      <SelectableBox
                        key={st.id}
                        selected={active}
                        onSelect={() => setLoopSimStep(st.id)}
                        ringId="retrieval-stage-ring"
                        className="p-4 flex flex-col justify-between gap-2.5"
                      >
                        <div className="space-y-2">
                          <div className="flex items-center justify-between gap-2">
                            <Badge tone={st.status === "positive" ? "positive" : st.status === "warning" ? "warning" : "brand"}>
                              {isVi ? st.tagVi : st.tagEn}
                            </Badge>
                            <SelectionDot selected={active} />
                          </div>
                          <div className="text-sm font-bold text-[var(--ink-primary)] leading-snug">{isVi ? st.titleVi : st.titleEn}</div>
                          <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">{isVi ? st.detailVi : st.detailEn}</p>
                        </div>
                        <div className="pt-2.5 border-t border-[var(--border-default)] font-mono-code text-[10.5px] text-[var(--ink-muted)]">
                          {st.budget}
                        </div>
                      </SelectableBox>
                    );
                  })}
                </div>
              </LayoutGroup>
            </Panel>

            {/* Two-Column Explicit Contrast: Before vs After First Decision */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              <Panel className="p-5 space-y-3">
                <Badge tone="brand">{isVi ? "Tầng A · Trước quyết định đầu tiên" : "Stage A · Before First Decision"}</Badge>
                <h3 className="text-base font-bold">{isVi ? "Truy xuất lai, Cache & Thử lại trong đồ thị" : "Hybrid Search, Query Cache & In-Graph Retries"}</h3>
                <ul className="space-y-2 text-xs text-[var(--ink-secondary)] list-disc pl-4 m-0 leading-relaxed">
                  <li>{isVi ? "Worker nhóm câu hỏi chuẩn hóa theo phạm vi và cache theo (query, scope, top-k) — trúng cache không trừ ngân sách tìm kiếm." : "Workers group normalized queries by filing scope and cache (query, scope, top-k) — cache hits cost 0 retrieval calls."}</li>
                  <li>{isVi ? "Chính sách cục bộ (-LocalOnly): bắt đầu từ statement -> thiếu phủ sẽ mở rộng 1 lượt SQLite FTS5/BM25 -> MiniLM chấm lại 8 cặp (adaptive) hoặc 4 cặp (adaptive_v2)." : "File-backed policies (-LocalOnly): start from statement -> 1 scoped SQLite FTS5/BM25 expansion on gap -> MiniLM rescores up to 8 pairs (adaptive) or 4 pairs (adaptive_v2)."}</li>
                  <li>{isVi ? "Trên RESEARCH, table_worker thử lại tác vụ gặp OSError hoặc phát truy vấn chuyên biệt cho bảng còn thiếu trong phần ngân sách còn lại." : "On RESEARCH, table_worker retries OSError failures or issues a table-specific follow-up query within remaining route budget."}</li>
                </ul>
              </Panel>
              <Panel className="p-5 space-y-3">
                <Badge tone="warning">{isVi ? "Tầng B · Sau quyết định đầu tiên (Tùy chọn)" : "Stage B · After First Decision (Opt-In)"}</Badge>
                <h3 className="text-base font-bold">{isVi ? "Đọc bù khóa bằng chứng & Phục hồi ngoại tuyến" : "Evidence-Gated Reader & Single-Pass Offline Recovery"}</h3>
                <ul className="space-y-2 text-xs text-[var(--ink-secondary)] list-disc pl-4 m-0 leading-relaxed">
                  <li>{isVi ? "Mặc định TẮT ở bản gói tiêu chuẩn (cấp khóa Groq cho bộ viết văn không tự kích hoạt đọc bù)." : "OFF by default in the standard bundle loader (configuring a Groq writer key alone does not activate fallback)."}</li>
                  <li>{isVi ? "Evidence-Gated Reader: xem xét lại ca ABSTAIN/PARTIAL/UNSUPPORTED hợp lệ trên sổ bằng chứng cô lập (<=2 vòng ở R0/R6/R7). Chỉ ứng viên đạt VERIFIED/PARTIAL mới thay thế kết quả cũ." : "Evidence-Gated Reader: inspects eligible ABSTAIN/PARTIAL/UNSUPPORTED cases inside an isolated ledger (<=2 rounds on R0/R6/R7). Only a winning VERIFIED/PARTIAL candidate replaces the prior answer."}</li>
                  <li>{isVi ? "Single-Pass Offline Recovery: chạy độc lập cả khi không dùng LLM ngoài, bảo toàn câu đã xác minh, tái lập trích dẫn hoặc giới hạn câu đa ý về PARTIAL an toàn." : "Single-Pass Offline Recovery: runs even without hosted LLMs, protects previously supported claims, rebuilds citations, and safely scopes multipart answers to PARTIAL."}</li>
                </ul>
              </Panel>
            </div>
          </div>
        )}

        {/* ========================= LENS 3: US SEC EDGAR & DUAL FASTAPI PILOT ========================= */}
        {lens === "sec_live" && (
          <div className="space-y-6">
            <Panel className="p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <Badge tone="brand">src/runtime/live_sec.py · src/enterprise/pilot_api.py · src/mcp/sec_server.py</Badge>
                  <h2 className="text-xl font-bold mt-2">
                    {isVi
                      ? "Tự kéo SEC EDGAR theo mốc công bố & Hai kiến trúc triển khai FastAPI"
                      : "Point-in-Time Live SEC EDGAR Acquisition & Dual FastAPI Deployment"}
                  </h2>
                  <p className="text-sm text-[var(--ink-secondary)] mt-1 max-w-[850px]">
                    {isVi
                      ? "LiveSecService tự phân giải CIK, khám phá hồ sơ 10-K/10-Q/8-K và bản sửa đổi /A hợp lệ tại ngày knowledge_as_of, khóa mọi con số vào ô HTML/XBRL với biên nhận SHA-256 — đồng nhất tuyệt đối giữa Web UI, CLI, Enterprise Pilot và 10 công cụ MCP."
                      : "LiveSecService resolves tickers to CIKs, discovers eligible 10-K/10-Q/8-K and /A amendments on or before knowledge_as_of, and binds every fact to verified HTML/XBRL locators with SHA-256 receipts — identical across Web UI, CLI, Enterprise Pilot, and MCP."}
                  </p>
                </div>
                <Button variant="secondary" size="sm" onClick={() => setLens("mcp")}>
                  <Terminal className="w-3.5 h-3.5" /> {isVi ? "Xem 10 công cụ MCP" : "View 10 MCP Tools"}
                </Button>
              </div>

              <svg viewBox="0 0 1120 420" className="w-full h-auto block select-none" role="img" aria-label="On-demand SEC EDGAR and MCP acquisition pipeline">
                <defs>
                  <marker id="s-arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--brand-accent)" />
                  </marker>
                  <marker id="s-pos" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--positive)" />
                  </marker>
                </defs>

                <rect x="20" y="42" width="180" height="72" rx="9" fill="var(--bg-surface)" stroke="var(--border-strong)" strokeWidth="1.5" />
                <text x="34" y="68" fontSize="12" fontWeight="700" fill="var(--ink-primary)">Web UI · NDJSON</text>
                <text x="34" y="88" fontSize="10" fill="var(--ink-secondary)">POST /api/research</text>

                <rect x="20" y="148" width="180" height="72" rx="9" fill="var(--brand-subtle)" stroke="var(--brand-accent)" strokeWidth="1.8" />
                <text x="34" y="174" fontSize="12" fontWeight="700" fill="var(--brand-accent)">MCP Agents (10 Tools)</text>
                <text x="34" y="194" fontSize="10" fill="var(--ink-secondary)">Claude · Cursor · Codex</text>

                <rect x="20" y="254" width="180" height="72" rx="9" fill="var(--bg-surface)" stroke="var(--border-strong)" strokeWidth="1.5" />
                <text x="34" y="280" fontSize="12" fontWeight="700" fill="var(--ink-primary)">Enterprise Pilot</text>
                <text x="34" y="300" fontSize="10" fill="var(--ink-secondary)">HTTP 202 · PG Worker</text>

                <rect x="246" y="122" width="194" height="124" rx="10" fill="var(--warning-bg)" stroke="var(--warning)" strokeWidth="2" />
                <text x="260" y="148" fontSize="12" fontWeight="700" fill="var(--warning)">1. SourceCache Check</text>
                <text x="260" y="170" fontSize="10.5" fill="var(--ink-primary)">{isVi ? "Tìm theo CIK + Kỳ + Cutoff" : "Lookup CIK + Period + Cutoff"}</text>
                <text x="260" y="190" fontSize="10" fill="var(--ink-secondary)">• {isVi ? "Có sẵn -> Đọc ngay (~29ms)" : "Hit -> Serve instantly (~29ms)"}</text>
                <text x="260" y="208" fontSize="10" fill="var(--ink-secondary)">• {isVi ? "Thiếu -> Tự kéo EDGAR!" : "Miss -> Trigger Auto-Fetch!"}</text>
                <text x="260" y="232" fontSize="9.5" fontFamily="monospace" fill="var(--warning)">knowledge_as_of locked</text>

                <rect x="492" y="28" width="286" height="82" rx="10" fill="var(--positive-bg)" stroke="var(--positive)" strokeWidth="1.8" />
                <text x="508" y="54" fontSize="12" fontWeight="700" fill="var(--positive)">{isVi ? "ĐÃ CÓ CACHE -> PHẢN HỒI NGAY" : "CACHE HIT -> INSTANT VERIFIED SERVE"}</text>
                <text x="508" y="75" fontSize="10.5" fill="var(--ink-primary)">{isVi ? "Dùng lại ảnh chụp SHA-256 đã xác minh (0 gọi mạng)" : "Reuses verified SHA-256 snapshot (0 network calls)"}</text>
                <text x="508" y="94" fontSize="9.5" fontFamily="monospace" fill="var(--positive)">.local/filingscope/live-sec/ · SHA-256</text>

                <rect x="492" y="150" width="286" height="224" rx="12" fill="var(--bg-surface)" stroke="var(--brand-accent)" strokeWidth="2" />
                <text x="508" y="176" fontSize="12.5" fontWeight="700" fill="var(--brand-accent)">2. {isVi ? "CHƯA CÓ -> TỰ KÉO TỪ SEC EDGAR" : "CACHE MISS -> AUTO-FETCH SEC EDGAR"}</text>
                <text x="508" y="200" fontSize="10.5" fill="var(--ink-primary)">① {isVi ? "Ánh xạ mã CP -> CIK chính thức SEC" : "Resolve ticker -> official SEC CIK"}</text>
                <text x="508" y="222" fontSize="10.5" fill="var(--ink-primary)">② {isVi ? "Gọi submissions + phân trang lịch sử & bản /A" : "Fetch submissions + historical filings.files + /A"}</text>
                <text x="508" y="244" fontSize="10.5" fill="var(--ink-primary)">③ {isVi ? "Lọc cứng filed_date <= knowledge_as_of" : "Filter strictly filed_date <= knowledge_as_of"}</text>
                <text x="508" y="266" fontSize="10.5" fill="var(--ink-primary)">④ {isVi ? "Tải HTML gốc + XBRL CompanyFacts (<= 2 req/s)" : "Download official HTML + XBRL Facts (<= 2 req/s)"}</text>
                <text x="508" y="288" fontSize="10.5" fill="var(--ink-primary)">⑤ {isVi ? "Tìm thuyết minh EFTS có trần (<= 2 hồ sơ, 2 phụ lục)" : "Bounded EFTS topical search (<= 2 acc + 2 exh)"}</text>
                <text x="508" y="314" fontSize="10.5" fontWeight="700" fill="var(--positive)">⑥ {isVi ? "Khóa fact -> ô HTML gốc + mã băm SHA-256" : "Bind every fact -> exact HTML cell + SHA-256"}</text>
                <text x="508" y="338" fontSize="10" fill="var(--ink-secondary)">{isVi ? "Ghi nguyên tử vào SourceCache dùng chung!" : "Atomically staged into shared SourceCache!"}</text>
                <text x="508" y="360" fontSize="9.5" fontFamily="monospace" fill="var(--ink-muted)">SEC_USER_AGENT · Rate Limiter · Zero look-ahead</text>

                <rect x="826" y="106" width="274" height="196" rx="12" fill="var(--brand-subtle)" stroke="var(--brand-primary)" strokeWidth="2" />
                <text x="842" y="134" fontSize="12.5" fontWeight="700" fill="var(--ink-primary)">3. {isVi ? "Đầu ra chuẩn & Lưu đệm chung" : "Audited Output & Shared Cache"}</text>
                <text x="842" y="160" fontSize="10.5" fill="var(--ink-primary)">• {isVi ? "Trả lời có trích dẫn & liên kết SEC gốc" : "Verified answer + official EDGAR URL"}</text>
                <text x="842" y="182" fontSize="10.5" fill="var(--ink-primary)">• {isVi ? "Lưới 8–12 quý + Excel công thức (LibreOffice)" : "8–12Q peer grid + live-formula .xlsx"}</text>
                <text x="842" y="204" fontSize="10.5" fill="var(--ink-primary)">• {isVi ? "Phân rã biến động biên lợi nhuận" : "Margin bridge (math + MD&A drivers)"}</text>
                <text x="842" y="226" fontSize="10.5" fill="var(--ink-primary)">• {isVi ? "Độ đồng nhất tuyệt đối UI = CLI = MCP" : "Byte-level parity: UI = CLI = MCP"}</text>
                <text x="842" y="256" fontSize="10" fontWeight="700" fill="var(--positive)">✓ {isVi ? "Lần hỏi sau phản hồi ngay từ Cache" : "Next query hits local cache instantly"}</text>
                <text x="842" y="282" fontSize="9.5" fontFamily="monospace" fill="var(--ink-muted)">evidence_fingerprint (SHA-256)</text>

                <path d="M 200 78 L 244 152" fill="none" stroke="var(--brand-accent)" strokeWidth="1.8" markerEnd="url(#s-arr)" />
                <path d="M 200 184 L 244 184" fill="none" stroke="var(--brand-accent)" strokeWidth="2.2" markerEnd="url(#s-arr)" className="fisco-arch-edge-flow" />
                <path d="M 200 290 L 244 216" fill="none" stroke="var(--brand-accent)" strokeWidth="1.8" markerEnd="url(#s-arr)" />

                <path d="M 440 150 L 490 70" fill="none" stroke="var(--positive)" strokeWidth="2.2" markerEnd="url(#s-pos)" />
                <path d="M 440 210 L 490 250" fill="none" stroke="var(--brand-accent)" strokeWidth="2.4" markerEnd="url(#s-arr)" className="fisco-arch-edge-flow" />

                <path d="M 778 68 L 824 150" fill="none" stroke="var(--positive)" strokeWidth="2" markerEnd="url(#s-pos)" />
                <path d="M 778 260 L 824 220" fill="none" stroke="var(--brand-accent)" strokeWidth="2.4" markerEnd="url(#s-arr)" className="fisco-arch-edge-flow" />
              </svg>
            </Panel>

            {/* Single-User Workspace vs Authenticated Enterprise Pilot Comparison */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              <Panel className="p-5 space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-base font-bold">{isVi ? "Single-User Workspace (compose.yaml)" : "Single-User Workspace (compose.yaml)"}</h3>
                  <Badge tone="positive">POST /api/research · NDJSON</Badge>
                </div>
                <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">
                  {isVi
                    ? "Phát trực tiếp tiến độ từng giai đoạn qua NDJSON trên loopback. Giữ một khe thực thi đồng thời (HTTP 409 nếu gửi trùng lúc đang chạy) và tích hợp Trợ lý Copilot chỉ đọc (/api/assistant) chuyển tiếp truy vấn về cùng luồng xác minh."
                    : "Streams real-time NDJSON progress events on loopback with one in-memory research slot (returning HTTP 409 on overlapping requests) plus the read-only Workspace Copilot (/api/assistant) delegating research back to /api/research."}
                </p>
              </Panel>
              <Panel className="p-5 space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-base font-bold">{isVi ? "Enterprise Pilot (deploy/docker-compose.yml)" : "Enterprise Pilot (deploy/docker-compose.yml)"}</h3>
                  <Badge tone="brand">HTTP 202 · OIDC / RBAC</Badge>
                </div>
                <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">
                  {isVi
                    ? "Xác thực OIDC JWT, kiểm tra Origin, phân quyền vai trò và bắt buộc Idempotency-Key. Tác vụ xếp hàng bền vững trong PostgreSQL trả về job_id (HTTP 202), để pilot_worker.py xử lý độc lập cho US_SEC và VN_HOSE kèm nhật ký kiểm toán."
                    : "Enforces OIDC sessions, Origin matching, RBAC roles, and Idempotency-Key. Persists research jobs in PostgreSQL returning HTTP 202 job_id so pilot_worker.py executes US_SEC and VN_HOSE workloads asynchronously with full audit records."}
                </p>
              </Panel>
            </div>
          </div>
        )}

        {/* ========================= LENS 4: VIETNAM AUTO-FETCH + UPLOAD PDF/IMAGE & OCR ========================= */}
        {lens === "vn_ocr" && (
          <div className="space-y-6">
            <Panel className="p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <Badge tone="positive">src/runtime/vietnam_provider.py · vn_table_extractor.py · vn_ocr_paddle.py</Badge>
                  <h2 className="text-xl font-bold mt-2">
                    {isVi
                      ? "Luồng BCTC Việt Nam: Tự kéo HOSE + Upload PDF/Ảnh OCR v5 & Khóa phạm vi VAS"
                      : "Vietnam VAS Pipeline: HOSE Auto-Fetch, PDF/Photo Offline OCR v5 & Scope Locks"}
                  </h2>
                  <p className="text-sm text-[var(--ink-secondary)] mt-1 max-w-[860px]">
                    {isVi
                      ? "Hỗ trợ cả hai kênh nạp dữ liệu: (A) Tự kéo PDF chính thức từ HOSE/Top-50 IR theo ngày công bố; và (B) Người dùng tải trực tiếp PDF hoặc ảnh chụp bảng (PNG/JPG/WebP) để chạy PaddleOCR v5 cục bộ, phát hiện vùng che đen, kiểm tra 6 đẳng thức VAS và cắt ảnh ô đối chiếu."
                      : "Supports dual Vietnam ingestion: (A) On-demand official HOSE/IR PDF fetching; and (B) Direct user upload of PDFs or table photos (PNG/JPG/WebP) processed with offline CPU PaddleOCR v5, dark-redaction checks, 6 VAS equations, and cropped cell verification."}
                  </p>
                </div>
                <Button variant="primary" size="sm" onClick={() => onNavigate("/workspace/documents")}>
                  <ImageIcon className="w-3.5 h-3.5" /> {isVi ? "Tải PDF / Ảnh BCTC ngay" : "Upload PDF / Photo Now"}
                </Button>
              </div>

              <svg viewBox="0 0 1120 490" className="w-full h-auto block select-none" role="img" aria-label="Vietnam VAS auto-fetch, user PDF/image upload, and offline PaddleOCR pipeline">
                <defs>
                  <marker id="v-arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--positive)" />
                  </marker>
                  <marker id="v-acc" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--brand-accent)" />
                  </marker>
                </defs>

                <rect x="20" y="24" width="284" height="176" rx="11" fill="var(--positive-bg)" stroke="var(--positive)" strokeWidth="2" />
                <text x="36" y="50" fontSize="12.5" fontWeight="700" fill="var(--positive)">
                  A. {isVi ? "TỰ KÉO HỒ SƠ HOSE / IR KHI THIẾU" : "AUTO-FETCH HOSE / TOP-50 IR"}
                </text>
                <text x="36" y="74" fontSize="10.5" fill="var(--ink-primary)">1. {isVi ? "Kiểm tra VnPilotCache + mốc cutoff" : "Check VnPilotCache + cutoff date"}</text>
                <text x="36" y="96" fontSize="10.5" fill="var(--ink-primary)">2. {isVi ? "Thiếu -> HoseLiveClient / Danh mục Top-50" : "Cache miss -> HoseLiveClient / Top-50"}</text>
                <text x="36" y="118" fontSize="10.5" fill="var(--ink-primary)">3. {isVi ? "Lọc đúng Hợp nhất / Riêng lẻ & năm" : "Match Consolidated / Parent & fiscal year"}</text>
                <text x="36" y="140" fontSize="10.5" fill="var(--ink-primary)">4. {isVi ? "Tải PDF nguyên tử + Kiểm mã băm SHA-256" : "Atomic PDF download + SHA-256 verify"}</text>
                <text x="36" y="168" fontSize="9.5" fontFamily="monospace" fill="var(--positive)">.local/vn-pilot/registry.json</text>

                <rect x="20" y="232" width="284" height="224" rx="11" fill="var(--brand-subtle)" stroke="var(--brand-accent)" strokeWidth="2" />
                <text x="36" y="258" fontSize="12.5" fontWeight="700" fill="var(--brand-accent)">
                  B. {isVi ? "UPLOAD PDF HOẶC ẢNH CHỤP BCTC" : "USER UPLOAD PDF OR TABLE PHOTO"}
                </text>
                <text x="36" y="282" fontSize="10.5" fill="var(--ink-primary)">1. {isVi ? "Kéo-thả .PDF hoặc .PNG / .JPG / .WebP" : "Drop .PDF or .PNG / .JPG / .WebP"}</text>
                <text x="36" y="304" fontSize="10.5" fill="var(--ink-primary)">2. {isVi ? "Nếu là ảnh -> Đóng gói PDF 1.4 tại trình duyệt" : "If image -> Client-side lossless PDF 1.4"}</text>
                <text x="36" y="326" fontSize="10.5" fill="var(--ink-primary)">3. {isVi ? "POST /api/vn/upload (<= 38 MiB, period_end)" : "POST /api/vn/upload (<= 38 MiB, period_end)"}</text>
                <text x="36" y="348" fontSize="10.5" fill="var(--ink-primary)">4. {isVi ? "Khóa phạm vi consolidated | parent" : "Lock scope consolidated | parent"}</text>
                <text x="36" y="376" fontSize="10.5" fontWeight="700" fill="var(--brand-accent)">{isVi ? "→ Quy tắc truy vấn an toàn:" : "→ Safe Query Rules:"}</text>
                <text x="36" y="396" fontSize="10" fill="var(--ink-secondary)">• {isVi ? "Tệp chưa có ngày công bố cần ghim source_id" : "Undated uploads require selected_source_id"}</text>
                <text x="36" y="414" fontSize="10" fill="var(--ink-secondary)">• {isVi ? "Không tự quy đổi tiền tệ ngầm" : "No silent currency conversion performed"}</text>
                <text x="36" y="440" fontSize="9.5" fontFamily="monospace" fill="var(--brand-accent)">0 bytes sent to cloud LLMs</text>

                <rect x="332" y="148" width="214" height="156" rx="10" fill="var(--bg-surface)" stroke="var(--border-strong)" strokeWidth="2" />
                <text x="348" y="174" fontSize="12" fontWeight="700" fill="var(--ink-primary)">1. classify_pdf_pages()</text>
                <text x="348" y="196" fontSize="10.5" fill="var(--ink-secondary)">{isVi ? "Soi từng trang PDF:" : "Inspects every page:"}</text>
                <text x="348" y="218" fontSize="10.5" fontWeight="600" fill="var(--positive)">• native_text → PyMuPDF (1–3s)</text>
                <text x="348" y="240" fontSize="10.5" fontWeight="600" fill="var(--brand-accent)">• scanned / hybrid → PaddleOCR</text>
                <text x="348" y="264" fontSize="10" fill="var(--ink-secondary)">{isVi ? "Khóa per-doc extraction_lock" : "Per-doc extraction_lock"}</text>
                <text x="348" y="286" fontSize="9.5" fontFamily="monospace" fill="var(--ink-muted)">VN NFC + diacritic normalize</text>

                <rect x="590" y="34" width="234" height="118" rx="10" fill="var(--positive-bg)" stroke="var(--positive)" strokeWidth="1.8" />
                <text x="606" y="60" fontSize="12" fontWeight="700" fill="var(--positive)">2A. Native PDF Table Parser</text>
                <text x="606" y="82" fontSize="10.5" fill="var(--ink-primary)">• {isVi ? "Bóc tách trực tiếp B01/B02/B03" : "Direct B01/B02/B03 table read"}</text>
                <text x="606" y="102" fontSize="10.5" fill="var(--ink-primary)">• {isVi ? "Tọa độ khung bao ô chính xác" : "Exact PDF cell bounding boxes"}</text>
                <text x="606" y="128" fontSize="9.5" fontFamily="monospace" fill="var(--positive)">~1–3s first read · 2.27ms p50</text>

                <rect x="590" y="182" width="234" height="260" rx="10" fill="var(--bg-surface)" stroke="var(--brand-accent)" strokeWidth="2.2" />
                <text x="606" y="208" fontSize="12" fontWeight="700" fill="var(--brand-accent)">2B. Offline PaddleOCR v5 (CPU)</text>
                <text x="606" y="230" fontSize="10.5" fill="var(--ink-primary)">• PP-OCRv5_mobile_det + latin rec</text>
                <text x="606" y="252" fontSize="10.5" fill="var(--ink-primary)">• {isVi ? "Kiểm băm SHA-256 trọng số OCR" : "SHA-256 pinned local weights"}</text>
                <text x="606" y="274" fontSize="10.5" fontWeight="700" fill="var(--warning)">• _detect_dark_occlusion()</text>
                <text x="606" y="292" fontSize="10" fill="var(--ink-secondary)">{isVi ? "  Phát hiện vết bôi đen / che số" : "  Flags blacked-out redaction bars"}</text>
                <text x="606" y="314" fontSize="10.5" fill="var(--ink-primary)">• bounded cell re-OCR</text>
                <text x="606" y="334" fontSize="10" fill="var(--ink-secondary)">{isVi ? "  Quét lại ô mờ cục bộ chống lệch" : "  Re-OCRs low-confidence cells tightly"}</text>
                <text x="606" y="360" fontSize="10.5" fill="var(--ink-primary)">• {isVi ? "Tìm thuyết minh FTS5 + E5" : "Narrative search: FTS5 + E5"}</text>
                <text x="606" y="388" fontSize="10" fill="var(--positive)" fontWeight="600">{isVi ? "✓ Lưu cache vĩnh viễn sau lần đầu" : "✓ Cached permanently after 1st run"}</text>
                <text x="606" y="416" fontSize="9.5" fontFamily="monospace" fill="var(--ink-muted)">100% offline · 0 external calls</text>

                <rect x="866" y="96" width="236" height="278" rx="12" fill="var(--bg-surface)" stroke="var(--positive)" strokeWidth="2.2" />
                <text x="882" y="124" fontSize="12.5" fontWeight="700" fill="var(--positive)">3. {isVi ? "Kiểm toán VAS & Lưu bằng chứng" : "VAS Audit & Visual Evidence"}</text>
                <text x="882" y="150" fontSize="10.5" fill="var(--ink-primary)">• {isVi ? "Tự nhận chuẩn kế toán:" : "Auto-detect accounting regime:"}</text>
                <text x="892" y="168" fontSize="10" fill="var(--ink-secondary)">TT200 ({isVi ? "Doanh nghiệp" : "Corporate"})</text>
                <text x="892" y="184" fontSize="10" fill="var(--ink-secondary)">TT49 ({isVi ? "Ngân hàng" : "Banking"})</text>
                <text x="892" y="200" fontSize="10" fill="var(--ink-secondary)">TT210 ({isVi ? "Chứng khoán" : "Brokerage"})</text>
                <text x="882" y="226" fontSize="10.5" fontWeight="700" fill="var(--ink-primary)">• verify_vas_six_equations()</text>
                <text x="892" y="244" fontSize="10" fill="var(--ink-secondary)">{isVi ? "Kiểm chéo Tài sản = Nợ + VCSH..." : "Cross-checks Assets = Liab + Eq..."}</text>
                <text x="882" y="270" fontSize="10.5" fontWeight="700" fill="var(--brand-accent)">• render_pdf_cell_crop_png()</text>
                <text x="892" y="288" fontSize="10" fill="var(--ink-secondary)">{isVi ? "Cắt ảnh PNG ô gốc + khung tọa độ" : "Crisp cropped cell PNG + bbox"}</text>
                <text x="882" y="314" fontSize="10.5" fill="var(--ink-primary)">• {isVi ? "Tách Q riêng vs Lũy kế YTD" : "Distinguishes standalone Q vs YTD"}</text>
                <text x="882" y="346" fontSize="9.5" fontFamily="monospace" fill="var(--positive)">106/106 bbox · 78/80 VN80 · $0</text>

                <path d="M 304 112 L 330 194" fill="none" stroke="var(--positive)" strokeWidth="2.2" markerEnd="url(#v-arr)" className="fisco-arch-edge-flow" />
                <path d="M 304 336 L 330 256" fill="none" stroke="var(--brand-accent)" strokeWidth="2.2" markerEnd="url(#v-acc)" className="fisco-arch-edge-flow" />

                <path d="M 546 196 L 588 94" fill="none" stroke="var(--positive)" strokeWidth="2" markerEnd="url(#v-arr)" />
                <path d="M 546 254 L 588 290" fill="none" stroke="var(--brand-accent)" strokeWidth="2.4" markerEnd="url(#v-acc)" className="fisco-arch-edge-flow" />

                <path d="M 824 94 L 864 172" fill="none" stroke="var(--positive)" strokeWidth="2" markerEnd="url(#v-arr)" />
                <path d="M 824 306 L 864 268" fill="none" stroke="var(--brand-accent)" strokeWidth="2.2" markerEnd="url(#v-acc)" className="fisco-arch-edge-flow" />
              </svg>
            </Panel>

            {/* Vietnam Conflict & Scope Safeguards */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              {[
                {
                  title: isVi ? "Tách bạch Hợp nhất vs Riêng lẻ" : "Consolidated vs. Separate Lock",
                  desc: isVi
                    ? "Báo cáo hợp nhất (Consolidated) và báo cáo Công ty mẹ (Parent) không bao giờ bị đánh tráo. Khi thiếu phạm vi yêu cầu, hệ thống báo thiếu thay vì thay thế ngầm."
                    : "Consolidated and parent-only statements are distinct scopes and are never cross-substituted. Missing scope triggers explicit PARTIAL or ABSTAIN.",
                },
                {
                  title: isVi ? "Phân biệt Quý riêng vs Lũy kế YTD" : "Standalone Quarter vs. YTD",
                  desc: isVi
                    ? "Hai cột có thể cùng ngày kết thúc kỳ (30/06) nhưng một cột là riêng Quý 2, cột kia là lũy kế 6 tháng. Bộ bóc tách đọc tiêu đề cột để không so sánh chéo."
                    : "A standalone Q2 column and a 6-month YTD column share the same period_end date; column headers and duration metadata prevent mixing flow windows.",
                },
                {
                  title: isVi ? "Trích dẫn nguyên văn & Minh bạch scan" : "Verbatim Quotes & Scan Honesty",
                  desc: isVi
                    ? "Tìm kiếm thuyết minh Việt Nam (FTS5/BM25 + tùy chọn multilingual E5) yêu cầu khớp trích dẫn gốc; bảng scan mờ hoặc bị bôi đen được gắn cờ thay vì suy đoán."
                    : "Vietnamese narrative search (SQLite FTS5/BM25 + optional multilingual E5) requires verbatim quote alignment; occluded or unreadable scans are flagged honestly.",
                },
              ].map((card) => (
                <Panel key={card.title} className="p-5 space-y-2">
                  <div className="text-sm font-bold text-[var(--ink-primary)]">{card.title}</div>
                  <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">{card.desc}</p>
                </Panel>
              ))}
            </div>
          </div>
        )}

        {/* ========================= LENS 5: TRUST BOUNDARIES ========================= */}
        {lens === "boundaries" && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
            {[
              {
                zone: isVi ? "Vùng 1 · Sandbox Trình duyệt (Không tin cậy)" : "Zone 1 · Browser Sandbox (Untrusted)",
                badge: "CSP: default-src 'self'",
                tone: "brand" as const,
                items: isVi
                  ? [
                      "Không có khóa API nhà cung cấp, không mã bí mật, không CDN ngoài.",
                      "Ảnh chụp BCTC được đóng gói sang PDF 1.4 ngay trong bộ nhớ trình duyệt trước khi gửi nội bộ.",
                      "Mọi câu trả lời và trích dẫn được kết xuất qua cây React an toàn (chống XSS tuyệt đối).",
                    ]
                  : [
                      "Zero provider API keys, zero secrets, zero external CDN runtime dependencies.",
                      "Uploaded financial photos are converted to PDF 1.4 locally in browser memory before loopback upload.",
                      "All model text and filing snippets render safely through escaped React nodes (XSS-hardened).",
                    ],
              },
              {
                zone: isVi ? "Vùng 2 · Cổng HTTP nội bộ / Enterprise Auth" : "Zone 2 · Loopback / Enterprise Gateway",
                badge: "127.0.0.1 · OIDC · RBAC",
                tone: "positive" as const,
                items: isVi
                  ? [
                      "Chế độ cá nhân gắn chặt 127.0.0.1 (1 khe chạy đồng thời + HTTP 409); chế độ Pilot hỗ trợ OIDC JWT, tách tenant, RBAC và Idempotency-Key.",
                      "Kiểm tra giới hạn dung lượng tệp tải lên (<= 38 MiB), chữ ký đầu tệp %PDF- và chống thoát thư mục.",
                      "Áp đặt cùng chuẩn bảo mật giữa Web UI, CLI và 10 công cụ MCP.",
                    ]
                  : [
                      "Local research binds strictly to 127.0.0.1 (single slot + HTTP 409); Enterprise Pilot enforces OIDC JWT, tenant isolation, RBAC, and Idempotency-Key.",
                      "Validates upload byte limits (<= 38 MiB), %PDF- headers, and strict static path confinement.",
                      "Shared enforcement across Web UI, CLI, and all 10 stdio MCP tools.",
                    ],
              },
              {
                zone: isVi ? "Vùng 3 · Lõi Tất định, Cache SHA-256 & PostgreSQL 17" : "Zone 3 · Deterministic Core, SHA-256 Cache & PG17",
                badge: "Decimal · PaddleOCR · pgvector",
                tone: "positive" as const,
                items: isVi
                  ? [
                      "Lưu trữ hồ sơ theo địa chỉ nội dung SHA-256 (SourceCache & VnPilotCache) + mặc định PostgreSQL 17 pgvector HNSW.",
                      "Toàn bộ phép tính Python Decimal, OCR tiếng Việt và kiểm định 6 đẳng thức VAS chạy 100% cục bộ.",
                      "Cổng Fail-Closed giữ quyền quyết định cuối cùng—không mô hình ngôn ngữ nào có thể vượt qua.",
                    ]
                  : [
                      "Content-addressed SHA-256 storage (SourceCache & VnPilotCache) plus default PostgreSQL 17 pgvector HNSW.",
                      "Python Decimal math, offline CPU PaddleOCR v5, and 6 VAS accounting equations run 100% locally.",
                      "Fail-Closed Claim Verifier holds exclusive release authority—no generative model can bypass it.",
                    ],
              },
              {
                zone: isVi ? "Vùng 4 · Kết nối Ngoài Tùy chọn (Opt-In)" : "Zone 4 · Optional Outbound Connectors (Opt-In)",
                badge: "EDGAR <=2/s · HOSE · Groq",
                tone: "warning" as const,
                items: isVi
                  ? [
                      "Tự kéo SEC EDGAR (<= 2 req/s) và HOSE chính thức chỉ kích hoạt khi bật chế độ trực tuyến và thiếu tệp cục bộ.",
                      "Groq openai/gpt-oss-120b chỉ bật khi cấu hình khóa API cho tác vụ viết giải trình / dịch thuật có trần ngân sách.",
                      "BCTC người dùng tải lên không bao giờ bị gửi ra ngoài để huấn luyện mô hình bên thứ ba.",
                    ]
                  : [
                      "Polite SEC EDGAR (<= 2 req/s) and official HOSE auto-fetch run only when enabled and a filing is missing locally.",
                      "Groq openai/gpt-oss-120b activates only when configured for budgeted narrative writing or translation.",
                      "User-uploaded PDFs and images are never transmitted to external providers for model training.",
                    ],
              },
            ].map((z) => (
              <Panel key={z.zone} className="p-6 space-y-3">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <h2 className="text-base font-bold text-[var(--ink-primary)]">{z.zone}</h2>
                  <Badge tone={z.tone}>{z.badge}</Badge>
                </div>
                <ul className="space-y-2 text-sm text-[var(--ink-secondary)] list-disc pl-5 m-0 leading-relaxed">
                  {z.items.map((it) => (
                    <li key={it}>{it}</li>
                  ))}
                </ul>
              </Panel>
            ))}
          </div>
        )}

        {/* ========================= LENS 6: NATIVE 10-TOOL MCP SERVER ========================= */}
        {lens === "mcp" && (
          <div className="space-y-6">
            <Panel className="p-6 space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div className="space-y-2 max-w-[780px]">
                  <Badge tone="brand">Model Context Protocol (stdio JSON-RPC 2.0 · FastMCP)</Badge>
                  <h2 className="text-2xl font-bold tracking-tight">
                    {isVi ? "10 Công cụ MCP chuẩn cho Claude, Cursor, Codex & AI Agent" : "10 Typed MCP Financial Tools for Claude, Cursor, Codex & Agents"}
                  </h2>
                  <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">
                    {isVi
                      ? "Các công cụ MCP dùng chung chính xác kho SourceCache (SEC) và VnPilotCache (Việt Nam), giới hạn 2 req/s và mốc ngày knowledge_as_of như Web Workspace. Nếu Agent hỏi công ty hoặc kỳ chưa có trong máy, MCP tự động kéo hồ sơ hợp lệ, lưu đệm SHA-256 và trả về ô số liệu đã kiểm chứng."
                      : "All 10 MCP tools share the exact SourceCache (SEC), VnPilotCache (Vietnam), 2 req/s rate limit, and knowledge_as_of cutoff rules as the Web Workspace. Automatically uses FastMCP when installed or falls back cleanly to stdio JSON-RPC 2.0."}
                  </p>
                </div>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    navigator.clipboard?.writeText(mcpSnippet);
                    setCopiedMcp(true);
                    window.setTimeout(() => setCopiedMcp(false), 2000);
                  }}
                >
                  {copiedMcp ? <Check className="w-3.5 h-3.5 text-[var(--positive)]" /> : <Copy className="w-3.5 h-3.5" />}
                  {copiedMcp ? (isVi ? "Đã sao chép mcp.json" : "Copied mcp.json") : (isVi ? "Sao chép cấu hình mcp.json" : "Copy mcp.json")}
                </Button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-3">
                {MCP_TOOLS.map((tool) => (
                  <div key={tool.name} className="p-3.5 rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-subtle)]/55 space-y-1.5 fisco-card-lift">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--brand-accent)]">{tool.group}</div>
                    <div className="font-mono-code text-[12px] font-bold text-[var(--ink-primary)] break-all">{tool.name}</div>
                    <p className="text-[11.5px] text-[var(--ink-secondary)] leading-relaxed m-0">
                      {isVi ? tool.descVi : tool.descEn}
                    </p>
                  </div>
                ))}
              </div>

              <div className="rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-subtle)] p-4 space-y-2">
                <div className="flex items-center justify-between text-xs font-semibold text-[var(--ink-secondary)]">
                  <span className="inline-flex items-center gap-1.5">
                    <Server className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
                    {isVi ? "Cấu hình chạy trực tiếp cho Claude Desktop / Cursor / Windsurf" : "Ready-to-paste client config for Claude Desktop / Cursor / Windsurf"}
                  </span>
                  <span className="font-mono-code text-[11px] text-[var(--ink-muted)]">src/mcp/sec_server.py</span>
                </div>
                <pre className="m-0 text-xs font-mono-code text-[var(--ink-primary)] overflow-x-auto leading-relaxed">
                  {mcpSnippet}
                </pre>
                <p className="m-0 text-[11.5px] text-[var(--ink-muted)] leading-relaxed">
                  {isVi
                    ? "Thay \"/path/to/fisco\" bằng đường dẫn tuyệt đối tới thư mục mã nguồn cục bộ (ví dụ \"C:\\\\path\\\\to\\\\fisco\" trên Windows) và cập nhật SEC_USER_AGENT bằng email liên hệ hợp lệ."
                    : "Replace \"/path/to/fisco\" with your local checkout path (for example, \"C:\\\\path\\\\to\\\\fisco\" on Windows) and set SEC_USER_AGENT to your contact email."}
                </p>
              </div>
            </Panel>
          </div>
        )}
      </AnimatedSwap>

      {/* Quick cross-links footer */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-2">
        <button
          type="button"
          onClick={() => onNavigate("/how-it-works/us-sec")}
          className="p-4 rounded-[12px] border border-[var(--border-default)] bg-[var(--bg-surface)] flex items-center justify-between gap-3 fisco-card-lift cursor-pointer text-left"
        >
          <div className="flex items-center gap-3">
            <Database className="w-4 h-4 text-[var(--brand-accent)] shrink-0" />
            <div>
              <div className="text-sm font-bold text-[var(--ink-primary)]">{isVi ? "Quy trình US SEC chi tiết" : "U.S. SEC Pipeline Deep-Dive"}</div>
              <div className="text-xs text-[var(--ink-muted)]">{isVi ? "10-K, 10-Q, 8-K, XBRL & So sánh chính sách" : "10-K, 10-Q, 8-K, XBRL & Policy Replay"}</div>
            </div>
          </div>
          <ArrowRight className="w-4 h-4 text-[var(--ink-muted)] shrink-0" />
        </button>
        <button
          type="button"
          onClick={() => onNavigate("/how-it-works/vietnam")}
          className="p-4 rounded-[12px] border border-[var(--border-default)] bg-[var(--bg-surface)] flex items-center justify-between gap-3 fisco-card-lift cursor-pointer text-left"
        >
          <div className="flex items-center gap-3">
            <FileSearch className="w-4 h-4 text-[var(--positive)] shrink-0" />
            <div>
              <div className="text-sm font-bold text-[var(--ink-primary)]">{isVi ? "Quy trình BCTC Việt Nam" : "Vietnam VAS Pipeline Deep-Dive"}</div>
              <div className="text-xs text-[var(--ink-muted)]">{isVi ? "TT200/TT49/TT210, OCR & Kiểm soát Cutoff" : "TT200/TT49/TT210, OCR & Cutoff Control"}</div>
            </div>
          </div>
          <ArrowRight className="w-4 h-4 text-[var(--ink-muted)] shrink-0" />
        </button>
        <button
          type="button"
          onClick={() => onNavigate("/benchmarks")}
          className="p-4 rounded-[12px] border border-[var(--border-default)] bg-[var(--bg-surface)] flex items-center justify-between gap-3 fisco-card-lift cursor-pointer text-left"
        >
          <div className="flex items-center gap-3">
            <Cpu className="w-4 h-4 text-[var(--brand-accent)] shrink-0" />
            <div>
              <div className="text-sm font-bold text-[var(--ink-primary)]">{isVi ? "Trung tâm Kiểm định & Số liệu" : "Verified Benchmark Center"}</div>
              <div className="text-xs text-[var(--ink-muted)]">{isVi ? "97,5% VN80 · 93,3% SEC · Công khai hậu tinh chỉnh & holdout" : "97.5% VN80 · 93.3% SEC · Post-tuning & holdout disclosed"}</div>
            </div>
          </div>
          <ArrowRight className="w-4 h-4 text-[var(--ink-muted)] shrink-0" />
        </button>
      </div>
    </div>
  );
}
