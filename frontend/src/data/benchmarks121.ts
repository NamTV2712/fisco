/**
 * Complete 121-Metric Verified Evaluation Dataset for FiSco
 * Primary SEC150 PostgreSQL 17 Rerun: c3d3e763e250076ba1fef3f9ad52d19d5cad4d5c (140/150 · 93.33%)
 * Primary VN80 PostgreSQL 17 + Custom RAGAS4 + Rerank A/B + DB/Load: fe8f2e469f3214e7b862ed0710a15b99b09886e2
 * Earlier Baselines: fe8f2e4 PG17 (121/150), fe8f2e4 Local Control (140/150), Frozen c97344e (139/150)
 * Scope: FinanceBench SEC150 (150q) + Vietnam Filings VN80 (80q; Sealed Test30 unopened)
 */

export type MetricStatus = "MEASURED" | "OFFLINE" | "UNMEASURED" | "NA";

export interface MetricCategoryMeta {
  id: string;
  num: number;
  labelEn: string;
  labelVi: string;
  count: number;
}

export interface Metric121Row {
  num: number;
  categoryId: string;
  name: string;
  statusSec: MetricStatus;
  statusVn: MetricStatus;
  secPg17: string;
  secEarlier: string;
  vnPg17: string;
  noteEn: string;
  noteVi: string;
}

export const METRIC_CATEGORIES: MetricCategoryMeta[] = [
  { id: "answer", num: 1, labelEn: "Answer Quality", labelVi: "1. Chất lượng trả lời", count: 10 },
  { id: "retrieval", num: 2, labelEn: "Retrieval Quality", labelVi: "2. Chất lượng truy xuất", count: 11 },
  { id: "rerank", num: 3, labelEn: "Reranking Quality", labelVi: "3. Xếp hạng lại (Rerank)", count: 6 },
  { id: "grounding", num: 4, labelEn: "Grounding & Citation", labelVi: "4. Bằng chứng & Trích dẫn", count: 12 },
  { id: "reasoning", num: 5, labelEn: "Financial Reasoning", labelVi: "5. Suy luận tài chính", count: 16 },
  { id: "safety", num: 6, labelEn: "Safety & Reliability", labelVi: "6. An toàn & Tin cậy", count: 12 },
  { id: "agentic", num: 7, labelEn: "Agentic Performance", labelVi: "7. Hiệu năng Agent", count: 14 },
  { id: "latency", num: 8, labelEn: "Latency & System", labelVi: "8. Độ trễ & Hệ thống", count: 19 },
  { id: "cost", num: 9, labelEn: "Cost & Efficiency", labelVi: "9. Chi phí & Tài nguyên", count: 12 },
  { id: "ragas", num: 10, labelEn: "RAGAS Evaluation", labelVi: "10. Đánh giá RAGAS", count: 9 },
];

export const COVERAGE_SUMMARY = {
  commitSecPg17: "c3d3e76",
  commitVnAndAux: "fe8f2e4",
  commitFrozen: "c97344e",
  totalMetrics: 121,
  applicableCombined: 120,
  combinedMeasured: 85,
  combinedOffline: 22,
  combinedQuantified: 107,
  combinedUnmeasured: 13,
  combinedNa: 1,
  secQuantified: 91,
  secMeasured: 67,
  secOffline: 24,
  vnQuantified: 93,
  vnMeasured: 70,
  vnOffline: 23,
  c3d3SecCostUsd: 0.033029,
  vnPg17CostUsd: 0.0,
  customRagas4CostUsd: 0.527536,
  primaryCombinedCostUsd: 0.560565,
  budgetCapUsd: 5.0,
};

export const GROUNDED_V2_MATRIX = [
  {
    metricEn: "Overall Pass Rate (Grounded V2 / VN80)",
    metricVi: "Tỷ lệ đạt chuẩn tổng thể (Grounded V2 / VN80)",
    earlierPg17: "80.67% (121/150)",
    localFe8: "93.33% (140/150)",
    pg17Sec: "93.33% (140/150)",
    pg17Vn: "97.50% (78/80)",
    highlight: true,
  },
  {
    metricEn: "Cohort 1 (Dev60 / Dev50)",
    metricVi: "Tập Dev (Dev60 / Dev50)",
    earlierPg17: "68.33% (41/60)",
    localFe8: "96.67% (58/60)",
    pg17Sec: "96.67% (58/60)",
    pg17Vn: "96.00% (48/50)",
  },
  {
    metricEn: "Cohort 2 (Val45 / Validation30)",
    metricVi: "Tập Validation (Val45 / Val30)",
    earlierPg17: "95.56% (43/45)",
    localFe8: "95.56% (43/45)",
    pg17Sec: "95.56% (43/45)",
    pg17Vn: "100.00% (30/30)",
    highlight: true,
  },
  {
    metricEn: "Cohort 3 (Former Holdout45* / Sealed Test30)",
    metricVi: "Tập Holdout45 (sau hiệu chỉnh)* / Sealed Test30",
    earlierPg17: "82.22% (37/45)",
    localFe8: "86.67% (39/45)",
    pg17Sec: "86.67% (39/45)",
    pg17Vn: "Sealed (Unopened)",
  },
  {
    metricEn: "Secondary Strict (M6 Strict)",
    metricVi: "Chấm nghiêm ngặt phụ (M6 Strict)",
    earlierPg17: "24.00% (36/150)",
    localFe8: "36.00% (54/150)",
    pg17Sec: "36.67% (55/150)",
    pg17Vn: "N/A",
    highlight: true,
  },
  {
    metricEn: "Runtime VERIFIED / PDF Spans Reopened",
    metricVi: "Runtime VERIFIED / Mở lại vùng PDF",
    earlierPg17: "129/150 · 417/467",
    localFe8: "150/150 · 492/492",
    pg17Sec: "150/150 · 490/490",
    pg17Vn: "60/80 · 106/106",
  },
  {
    metricEn: "Verdict: grounded_exact",
    metricVi: "Verdict: grounded_exact (khớp tuyệt đối)",
    earlierPg17: "66 (44.00%)",
    localFe8: "74 (49.33%)",
    pg17Sec: "74 (49.33%)",
    pg17Vn: "66/68 (97.06%)",
  },
  {
    metricEn: "Verdict: rounding_or_format_equivalent",
    metricVi: "Verdict: tương đương làm tròn / định dạng",
    earlierPg17: "13 (8.67%)",
    localFe8: "19 (12.67%)",
    pg17Sec: "19 (12.67%)",
    pg17Vn: "—",
  },
  {
    metricEn: "Verdict: grounded_qualitative_verified",
    metricVi: "Verdict: định tính đã xác minh",
    earlierPg17: "42 (28.00%)",
    localFe8: "47 (31.33%)",
    pg17Sec: "47 (31.33%)",
    pg17Vn: "2/2 narr · 8/8 var",
  },
  {
    metricEn: "Verdict: numeric_mismatch / polarity",
    metricVi: "Verdict: lệch số / ngược dấu",
    earlierPg17: "10 / 1",
    localFe8: "6 / 1",
    pg17Sec: "6 / 1",
    pg17Vn: "2/68 (regex)",
  },
  {
    metricEn: "Verdict: review_alternate_page / withheld",
    metricVi: "Verdict: trang thay thế / withheld",
    earlierPg17: "10 / 8",
    localFe8: "3 / 0",
    pg17Sec: "3 / 0",
    pg17Vn: "0 / 12 traps (100%)",
  },
  {
    metricEn: "Groq Calls · Cost · Latency (P50 / P95)",
    metricVi: "Gọi Groq · Chi phí · Độ trễ (P50 / P95)",
    earlierPg17: "46 · $0.193 · 107ms / 13.3s",
    localFe8: "7 · $0.032 · 44ms / 1.11s",
    pg17Sec: "7 · $0.033 · 102ms / 1.01s",
    pg17Vn: "0 · $0.00 · 30.3ms / 1.59s",
    highlight: true,
  },
];

export const CUSTOM_RAGAS4_COHORTS = [
  {
    cohort: "SEC150 PG17 · fe8f2e4 (All 150)",
    released: "142 / 150",
    faithfulness: 88.75,
    relevancy: 69.79,
    contextPrecision: 89.03,
    contextRecall: 89.53,
    similarity: 51.34,
  },
  {
    cohort: "SEC150 · Dev60 (fe8f2e4)",
    released: "52 / 60",
    faithfulness: 91.72,
    relevancy: 67.19,
    contextPrecision: 77.43,
    contextRecall: 81.67,
    similarity: null,
  },
  {
    cohort: "SEC150 · Val45 (fe8f2e4)",
    released: "45 / 45",
    faithfulness: 92.59,
    relevancy: 69.91,
    contextPrecision: 96.85,
    contextRecall: 98.07,
    similarity: null,
  },
  {
    cohort: "SEC150 · Former Holdout45 (fe8f2e4)",
    released: "45 / 45",
    faithfulness: 81.47,
    relevancy: 72.68,
    contextPrecision: 96.67,
    contextRecall: 91.48,
    similarity: null,
  },
  {
    cohort: "VN80 PG17 · fe8f2e4 (All 80)",
    released: "68 / 80",
    faithfulness: 71.11,
    relevancy: 20.15,
    contextPrecision: 99.17,
    contextRecall: 94.69,
    similarity: 43.7,
  },
  {
    cohort: "VN80 · Dev50 (fe8f2e4)",
    released: "44 / 50",
    faithfulness: 70.08,
    relevancy: 22.11,
    contextPrecision: 98.67,
    contextRecall: 98.0,
    similarity: null,
  },
  {
    cohort: "VN80 · Validation30 (fe8f2e4)",
    released: "24 / 30",
    faithfulness: 72.99,
    relevancy: 16.57,
    contextPrecision: 100.0,
    contextRecall: 89.17,
    similarity: null,
  },
];

export const PG17_DB_BENCHMARKS = [
  { labelEn: "Metadata Lookup (n=50)", labelVi: "Tra cứu Metadata (n=50)", p50: 0.91, p95: 1.39, p99: 2.48 },
  { labelEn: "GIN Full-Text Search (n=50)", labelVi: "Tìm toàn văn GIN FTS (n=50)", p50: 1.79, p95: 15.84, p99: 23.79 },
  { labelEn: "Hybrid RRF SQL (n=50)", labelVi: "Truy vấn lai Hybrid RRF (n=50)", p50: 2.59, p95: 5.59, p99: 6.11 },
  { labelEn: "pgvector HNSW Dense (n=50)", labelVi: "Vector pgvector HNSW (n=50)", p50: 7.61, p95: 18.13, p99: 26.99 },
  { labelEn: "Overall Microbench (n=200)", labelVi: "Tổng Microbenchmark (n=200)", p50: 2.37, p95: 15.3, p99: 24.76 },
  { labelEn: "In-Run VN Cache SQL (n=16)", labelVi: "SQL Cache VN80 thực chạy (n=16)", p50: 25.77, p95: 40.38, p99: 42.28 },
  { labelEn: "In-Run SEC PG17 c3d3e76 (n=130)", labelVi: "SQL SEC150 c3d3e76 (n=130)", p50: 28.87, p95: 59.91, p99: 80.03 },
];

export const RERANK_AB_COMPARISON = [
  { metric: "Recall@5", before: 16.98, after: 13.21, delta: "-3.77 pts" },
  { metric: "Recall@10", before: 30.19, after: 32.08, delta: "+1.89 pts" },
  { metric: "Recall@20", before: 50.94, after: 50.94, delta: "0.00 pts" },
  { metric: "Hit Rate@20", before: 52.83, after: 52.83, delta: "0.00 pts" },
  { metric: "MRR", before: 12.45, after: 10.29, delta: "-2.16 pts" },
  { metric: "MAP", before: 12.4, after: 10.16, delta: "-2.24 pts" },
  { metric: "nDCG@10", before: 15.01, after: 13.73, delta: "-1.28 pts" },
  { metric: "nDCG@20", before: 20.31, after: 18.58, delta: "-1.73 pts" },
];

export const RANKED_RETRIEVAL_COMPARISON = [
  { metric: "Ranked Coverage", c3d3Pg17: "41 / 150 (27.33%)", fe8Pg17: "53 / 150 (35.33%)", localFe8: "41 / 150 (27.33%)" },
  { metric: "Hits@1 / @3 / @5", c3d3Pg17: "1 / 3 / 4 (of 41)", fe8Pg17: "2 / 7 / 9 (of 53)", localFe8: "0 / 3 / 4 (of 41)" },
  { metric: "Hits@10 / @20", c3d3Pg17: "9/41 (22.0%) / 16/41 (39.0%)", fe8Pg17: "16/53 (30.2%) / 28/53 (52.8%)", localFe8: "9/41 (22.0%) / 16/41 (39.0%)" },
  { metric: "All-Gold@10 / @20", c3d3Pg17: "9/41 (22.0%) / 15/41 (36.6%)", fe8Pg17: "16/53 (30.2%) / 26/53 (49.1%)", localFe8: "9/41 (22.0%) / 15/41 (36.6%)" },
  { metric: "Precision@10 (fe8f2e4)", c3d3Pg17: "109 direct-path hits", fe8Pg17: "0.0302 (Recall@20: 0.5094)", localFe8: "0.0220 (Recall@20: 0.3780)" },
  { metric: "MRR / MAP (fe8f2e4)", c3d3Pg17: "65/65 calls · 68.0ms P50", fe8Pg17: "0.1245 / 0.1240", localFe8: "0.0683 / 0.0679" },
  { metric: "nDCG@10 / @20 (fe8f2e4)", c3d3Pg17: "97 direct → 109 direct", fe8Pg17: "0.1501 / 0.2031", localFe8: "0.0909 / 0.1311" },
];

export const COST_LEDGER_ROWS = [
  { runEn: "SEC150 · PostgreSQL 17 Rerun (c3d3e76 · 140/150)", runVi: "SEC150 · PostgreSQL 17 Rerun (c3d3e76 · 140/150)", calls: "7", inTok: "80,797", outTok: "8,961", usd: "$0.033029", scope: "Primary" },
  { runEn: "VN80 · PostgreSQL 17 Primary (fe8f2e4 · 78/80)", runVi: "VN80 · PostgreSQL 17 Chính (fe8f2e4 · 78/80)", calls: "0", inTok: "0", outTok: "0", usd: "$0.000000", scope: "Primary" },
  { runEn: "Custom RAGAS 4-Metric (230/230 · fe8f2e4 · medium)", runVi: "Custom RAGAS 4-Metric (230/230 · fe8f2e4 · medium)", calls: "880", inTok: "790,459", outTok: "375,612", usd: "$0.527536", scope: "Primary" },
  { runEn: "SEC150 · File-backed Control (fe8f2e4 · 140/150)", runVi: "SEC150 · File-backed Đối chứng (fe8f2e4 · 140/150)", calls: "7", inTok: "77,469", outTok: "9,174", usd: "$0.032081", scope: "Control" },
  { runEn: "Earlier SEC150 PG17 Pre-Fix (fe8f2e4 · 121/150)", runVi: "SEC150 PG17 Bản trước sửa lỗi (fe8f2e4 · 121/150)", calls: "46", inTok: "480,793", outTok: "48,367", usd: "$0.193025", scope: "Earlier" },
];

export const ALL_121_METRICS: Metric121Row[] = [
  // Category 1 — Answer Quality (10)
  { num: 1, categoryId: "answer", name: "Overall Pass Rate", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "93.33% (140/150 V2 · M6 55/150)", secEarlier: "fe8 PG 80.7% · Loc 93.3%", vnPg17: "97.50% (78/80 · Val30 30/30)", noteEn: "SEC PG17 rerun c3d3e76 (1st-exp Holdout45 = 13/45); VN80 PG17 fe8f2e4.", noteVi: "SEC PG17 chạy lại c3d3e76 (Holdout lần đầu 13/45); VN80 PG17 fe8f2e4." },
  { num: 2, categoryId: "answer", name: "Answer Correctness (Rule-based)", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "93.33% (140/150 V2 · c3d3e76)", secEarlier: "fe8 PG 80.7% · Loc 93.3%", vnPg17: "97.50% (78/80 · 66/68 ans)", noteEn: "Deterministic Grounded V2 / VN80 Rubric; LLM-judge version in #118.", noteVi: "Chấm quy tắc Grounded V2 / VN80 Rubric; bản LLM-judge ở #118." },
  { num: 3, categoryId: "answer", name: "Numerical Accuracy", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "93.94% (93/99 · c3d3e76)", secEarlier: "fe8 PG 88.8% (79/89)", vnPg17: "96.97% (64/66)", noteEn: "74 exact + 19 rounding/format vs 6 numeric mismatches on c3d3e76.", noteVi: "74 khớp tuyệt đối + 19 làm tròn vs 6 lệch số trên c3d3e76." },
  { num: 4, categoryId: "answer", name: "Qualitative Accuracy", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "97.92% (47/48 · c3d3e76)", secEarlier: "fe8 PG 97.7% (42/43)", vnPg17: "100.00% (2/2 narr · 8/8 var)", noteEn: "Grounded qualitative & variance-explanation accuracy.", noteVi: "Độ chính xác thuyết minh định tính & biến động." },
  { num: 5, categoryId: "answer", name: "Grounded Exact Accuracy", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "93.33% V2 (strict 74/150)", secEarlier: "fe8 PG 80.7% (strict 66)", vnPg17: "97.06% (66/68 answerable)", noteEn: "Answer + numeric + citation support gate.", noteVi: "Khớp đồng thời đáp án, số liệu và nguồn trích dẫn." },
  { num: 6, categoryId: "answer", name: "Answer Relevancy (Custom RAGAS)", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "0.6979 (fe8f2e4 n=142 · 0.661 all)", secEarlier: "Pinned to fe8f2e4 PG17", vnPg17: "0.2015 (n=68 rel · EN-embed)", noteEn: "VN penalized by English-only all-MiniLM-L6-v2 vs Vietnamese prompts.", noteVi: "VN bị dìm do embedding all-MiniLM-L6-v2 chỉ tối ưu tiếng Anh." },
  { num: 7, categoryId: "answer", name: "Claim Faithfulness", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "V2 93.3% (c3d3) · RAGAS 0.8875 (fe8)", secEarlier: "Verif 100% (553/553)", vnPg17: "Rule 97.06% · RAGAS 0.7111", noteEn: "Rule-based, internal verifier, and Custom RAGAS (fe8f2e4) kept separate.", noteVi: "Tách bạch rule-based, verifier nội bộ và Custom RAGAS (fe8f2e4)." },
  { num: 8, categoryId: "answer", name: "Task Completion Rate", statusSec: "MEASURED", statusVn: "UNMEASURED", secPg17: "99.33% (149/150 · c3d3e76)", secEarlier: "fe8 PG 86.0% · Loc 99.3%", vnPg17: "UNMEASURED (status 80/80)", noteEn: "SEC evaluate_task_completion contract; VN lacks contract schema.", noteVi: "Hợp đồng tác vụ trên SEC; VN chưa có schema task_contract." },
  { num: 9, categoryId: "answer", name: "Exact Match (EM)", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "3.33% (5/150 · Loc/fe8)", secEarlier: "fe8 PG 2.00% (3/150)", vnPg17: "0.00% (0/11 w/ display)", noteEn: "SQuAD-normalized lexical EM; low by design vs terse gold strings.", noteVi: "Khớp chuỗi chuẩn hóa; thấp do câu trả lời dài đầy đủ trích dẫn." },
  { num: 10, categoryId: "answer", name: "Answer F1 Score", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "0.2130 (Loc/fe8 · 148/150 identical)", secEarlier: "fe8 PG 0.1857 mean", vnPg17: "0.0687 mean (n=11)", noteEn: "Token-overlap F1 computed offline at $0 (c3d3e76 matched 148/150 texts).", noteVi: "F1 trùng lặp token tính offline ($0; c3d3e76 trùng văn bản 148/150 câu)." },

  // Category 2 — Retrieval Quality (11)
  { num: 11, categoryId: "retrieval", name: "Recall@1, @3, @5, @10, @20 (Page)", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "fe8 PG (n=53): 3.8/13.2/17.0/30.2/50.9%", secEarlier: "Loc (n=41): 0/7.3/9.8/22.0/37.8%", vnPg17: "1.000 @1–@20 (Tier-3 n=2)", noteEn: "Page-level on ranked queries; chunk-level unmeasured. c3d3e76 had 41 ranked.", noteVi: "Cấp trang trên câu có xếp hạng; cấp chunk chưa có nhãn vàng." },
  { num: 12, categoryId: "retrieval", name: "Precision@1, @3, @5, @10, @20 (Page)", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "fe8 PG: 3.8 / 4.4 / 3.4 / 3.0 / 2.6%", secEarlier: "Loc: 0 / 2.4 / 2.0 / 2.2 / 2.0%", vnPg17: "1.000 @1 (fixed-K @5=0.20)", noteEn: "Fixed-K macro page precision on ranked candidates.", noteVi: "Precision@K cấp trang trên danh sách ứng viên xếp hạng." },
  { num: 13, categoryId: "retrieval", name: "Hit Rate@1, @3, @5, @10, @20", statusSec: "MEASURED", statusVn: "OFFLINE", secPg17: "c3d3 (n=41): 1/3/4/9/16 (39.0% @20)", secEarlier: "fe8 PG (n=53): 28/53 (52.8%)", vnPg17: "100% @1 (2/2 Tier-3 narr)", noteEn: "c3d3e76 solved 109/150 via direct scoped readers (only 41 needed ranked).", noteVi: "c3d3e76 giải 109/150 trực tiếp theo bảng (chỉ 41 câu cần xếp hạng)." },
  { num: 14, categoryId: "retrieval", name: "Mean Reciprocal Rank (MRR)", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "0.1245 (fe8 PG n=53 · @20 0.1194)", secEarlier: "Loc n=41: 0.0683 · c97: 0.0904", vnPg17: "1.0000 (Tier-3 n=2)", noteEn: "Page-level MRR on ranked queries.", noteVi: "MRR cấp trang trên danh sách xếp hạng." },
  { num: 15, categoryId: "retrieval", name: "Mean Average Precision (MAP)", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "0.1240 (fe8 PG n=53 · @20 0.1183)", secEarlier: "Loc n=41: 0.0679 · c97: 0.0796", vnPg17: "1.0000 (Tier-3 n=2)", noteEn: "Page-level MAP over ranked candidates.", noteVi: "MAP cấp trang trên danh sách xếp hạng." },
  { num: 16, categoryId: "retrieval", name: "nDCG@5, @10, @20", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "0.1077 / 0.1501 / 0.2031 (fe8 PG)", secEarlier: "Loc: 0.0524 / 0.0909 / 0.1311", vnPg17: "1.0000 (Tier-3 n=2)", noteEn: "Binary page relevance nDCG on fe8f2e4 PG17 pool.", noteVi: "nDCG cấp trang trên tập ứng viên fe8f2e4 PG17." },
  { num: 17, categoryId: "retrieval", name: "Context Precision", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "RAGAS 0.8903 (fe8 · Val45 0.9685)", secEarlier: "Det AP 0.1245", vnPg17: "RAGAS 0.9917 (Val30 1.0000)", noteEn: "Full 230/230 Custom RAGAS (reasoning=medium, fe8f2e4).", noteVi: "Đủ 230/230 Custom RAGAS (reasoning=medium, fe8f2e4)." },
  { num: 18, categoryId: "retrieval", name: "Context Recall", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "RAGAS 0.8953 (fe8 · Val45 0.9807)", secEarlier: "Cited 0.9867", vnPg17: "RAGAS 0.9469 (Ans 0.9522)", noteEn: "Full 230/230 Custom RAGAS Context Recall (fe8f2e4).", noteVi: "Đủ 230/230 Custom RAGAS Context Recall (fe8f2e4)." },
  { num: 19, categoryId: "retrieval", name: "Ranked Retrieval Coverage", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "27.33% (41/150 · 109 direct · c3d3)", secEarlier: "fe8 PG: 35.33% (53/150)", vnPg17: "5.00% (4/80 Tier-3 · 76 direct)", noteEn: "Share invoking ranked search vs direct structured table/XBRL readers.", noteVi: "Tỷ lệ dùng tìm kiếm xếp hạng vs đọc trực tiếp bảng/XBRL." },
  { num: 20, categoryId: "retrieval", name: "Gold-Page Retrieval Coverage", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "Ranked 16/41 (39.0%) · All 15/41", secEarlier: "fe8 Cited 149/150 · PG 140/150", vnPg17: "Cited 100% (68/68 any & all)", noteEn: "Separates ranked top-20 coverage from final cited gold-page coverage.", noteVi: "Tách riêng phủ trang top-20 xếp hạng với phủ trang trích dẫn cuối." },
  { num: 21, categoryId: "retrieval", name: "Evidence Retrieval Accuracy", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "98.00% prov (147/150 · 3 alt page)", secEarlier: "fe8 PG 88.0% (132/150)", vnPg17: "Cited 100% (68/68 · 98/98 src)", noteEn: "c3d3e76 restored 147/150 provenance_ok on PostgreSQL 17.", noteVi: "c3d3e76 khôi phục 147/150 provenance_ok trên PostgreSQL 17." },

  // Category 3 — Reranking Quality (6)
  { num: 22, categoryId: "rerank", name: "Recall@K Before/After Reranking", statusSec: "MEASURED", statusVn: "NA", secPg17: "@5 17.0→13.2% · @10 30.2→32.1% (fe8)", secEarlier: "Loc @5 9.8→2.4% · @10 22.0→25.6%", vnPg17: "N/A (reranker off)", noteEn: "Controlled CPU A/B (ms-marco-MiniLM-L-6-v2, n=53, 894 pairs).", noteVi: "Thử nghiệm A/B CPU (ms-marco-MiniLM-L-6-v2, n=53, 894 cặp)." },
  { num: 23, categoryId: "rerank", name: "Precision@K Before/After Reranking", statusSec: "MEASURED", statusVn: "NA", secPg17: "@5 3.40→2.64% · @10 3.02→3.40%", secEarlier: "Loc @5 1.95→0.49% · @10 2.20→2.68%", vnPg17: "N/A", noteEn: "Controlled A/B on PG17 top-20 pool.", noteVi: "A/B có kiểm soát trên top-20 của PG17." },
  { num: 24, categoryId: "rerank", name: "MRR Before/After Reranking", statusSec: "MEASURED", statusVn: "NA", secPg17: "0.1245 → 0.1029 (MRR@20 0.119→0.098)", secEarlier: "Loc 0.0683 → 0.0682", vnPg17: "N/A", noteEn: "MiniLM reduced top-rank MRR on dense financial tables.", noteVi: "MiniLM làm giảm MRR top đầu trên bảng tài chính." },
  { num: 25, categoryId: "rerank", name: "nDCG@K Before/After Reranking", statusSec: "MEASURED", statusVn: "NA", secPg17: "@10 0.1501→0.1373 · @20 0.2031→0.1858", secEarlier: "Loc @10 0.0909→0.0991", vnPg17: "N/A", noteEn: "Negative nDCG delta across @5/@10/@20 on PG17 pool.", noteVi: "Biến động nDCG âm trên cả @5/@10/@20 trên tập PG17." },
  { num: 26, categoryId: "rerank", name: "Reranking Improvement (Δ)", statusSec: "MEASURED", statusVn: "NA", secPg17: "ΔR@5 -3.77% · ΔMRR -0.0216 (keep off)", secEarlier: "Loc ΔMRR -0.0001", vnPg17: "N/A", noteEn: "Empirically justifies keeping MiniLM disabled in production.", noteVi: "Bằng chứng thực nghiệm giữ tắt MiniLM ở production." },
  { num: 27, categoryId: "rerank", name: "Reranking Latency", statusSec: "MEASURED", statusVn: "NA", secPg17: "P50 688.1 ms · P95 897.7 ms (CPU)", secEarlier: "Loc P50 410.9 ms · P95 883.3 ms", vnPg17: "N/A", noteEn: "Isolated CPU cross-encoder scoring latency (Peak RAM 843 MB).", noteVi: "Độ trễ chấm điểm cross-encoder trên CPU (RAM 843 MB)." },

  // Category 4 — Grounding & Citation (12)
  { num: 28, categoryId: "grounding", name: "Faithfulness", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "V2 93.3% (c3d3) · RAGAS 0.8875 (fe8)", secEarlier: "fe8 PG V2 80.7%", vnPg17: "Rule 97.06% · RAGAS 0.7111", noteEn: "Cross-ref #7/#113; RAGAS and rule-based kept separate.", noteVi: "Tham chiếu #7/#113; tách bạch RAGAS và rule-based." },
  { num: 29, categoryId: "grounding", name: "Claim Faithfulness", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "V2 93.3% · RAGAS 0.8875 (fe8)", secEarlier: "Verif 100% (553/553)", vnPg17: "Rule 97.06% (66/68)", noteEn: "Internal verifier 0/553 unsupported claims.", noteVi: "Verifier nội bộ 0/553 nhận định thiếu nguồn." },
  { num: 30, categoryId: "grounding", name: "Citation Accuracy", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "98.00% prov (147/150 · c3d3e76)", secEarlier: "fe8 PG 88.0% · Loc 98.0%", vnPg17: "100.00% (98/98 · 68/68)", noteEn: "Gold (doc, page) alignment across cited sources.", noteVi: "Khớp trang gốc (doc, page) trên nguồn trích dẫn." },
  { num: 31, categoryId: "grounding", name: "Citation Correctness (≠ Reopen)", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "98.00% prov · 490/490 spans (c3d3)", secEarlier: "fe8 PG 88.0% / 77.9% spans", vnPg17: "100.00% (98/98 SHA+page+bbox)", noteEn: "Strictly distinguished from physical PDF span reopening (#37).", noteVi: "Phân tách chặt với mở lại vùng PDF vật lý (#37)." },
  { num: 32, categoryId: "grounding", name: "Citation Support Precision", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "93.29% (Loc 459/492 · c3d3 140/150)", secEarlier: "fe8 PG 77.94% (364/467)", vnPg17: "100.00% (98/98)", noteEn: "Checked raw spans on externally passing cases.", noteVi: "Tỷ lệ vùng trích dẫn thuộc ca đạt chuẩn ngoài." },
  { num: 33, categoryId: "grounding", name: "Citation Recall (Macro)", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "98.67% (Loc fe8 · parity on c3d3)", secEarlier: "fe8 PG 92.33%", vnPg17: "100.00% (1.0000 · n=68)", noteEn: "Macro gold-page recall across final citations.", noteVi: "Độ phủ macro trang gốc trong trích dẫn cuối." },
  { num: 34, categoryId: "grounding", name: "Citation Completeness", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "99.33% (149/150 failure-free · c3d3)", secEarlier: "fe8 PG 94.00% (141/150)", vnPg17: "100.00% (68/68)", noteEn: "Only 1 unresolved ref (04854) outside 490 checked spans on c3d3e76.", noteVi: "Chỉ 1 tham chiếu chưa giải (04854) ngoài 490 vùng kiểm tra trên c3d3e76." },
  { num: 35, categoryId: "grounding", name: "Any Gold-Page Coverage (Cited)", statusSec: "MEASURED", statusVn: "OFFLINE", secPg17: "99.33% (Loc 149/150 · c3d3 parity)", secEarlier: "fe8 PG 93.33% (140/150)", vnPg17: "100.00% (68/68)", noteEn: "At least one gold page cited (separate from ranked@20).", noteVi: "Trích dẫn ít nhất 1 trang gốc (tách riêng với ranked@20)." },
  { num: 36, categoryId: "grounding", name: "All Gold-Page Coverage (Cited)", statusSec: "MEASURED", statusVn: "OFFLINE", secPg17: "98.00% (147/150 · c3d3 parity)", secEarlier: "fe8 PG 91.33% (137/150)", vnPg17: "100.00% (68/68)", noteEn: "All gold pages cited (separate from ranked@20).", noteVi: "Trích dẫn đủ mọi trang gốc (tách riêng với ranked@20)." },
  { num: 37, categoryId: "grounding", name: "PDF Span Reopening Rate", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "100.00% (490/490 · c3d3e76)", secEarlier: "fe8 PG 89.29% (417/467)", vnPg17: "100.00% (106/106 bboxes)", noteEn: "100% verbatim physical PDF span reopening restored on PG17.", noteVi: "Khôi phục 100% mở lại nguyên văn đoạn trích trên PDF gốc với PG17." },
  { num: 38, categoryId: "grounding", name: "Evidence Grounding Accuracy", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "93.33% (140/150 V2 · c3d3e76)", secEarlier: "fe8 PG 80.67% (121/150)", vnPg17: "97.06% (66/68)", noteEn: "Combined answer correctness + evidence grounding gate.", noteVi: "Cổng kết hợp độ chính xác đáp án và bằng chứng." },
  { num: 39, categoryId: "grounding", name: "Unsupported Claim Rate", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "Ext 6.67% (10/150 · c3d3e76)", secEarlier: "fe8 PG Ext 14.79% (21/142)", vnPg17: "Ext 2.94% (2/68 regex)", noteEn: "Cut external release risk more than in half on c3d3e76 PG17.", noteVi: "Giảm hơn một nửa rủi ro phát hành sai trên c3d3e76 PG17." },

  // Category 5 — Financial Reasoning (16)
  { num: 40, categoryId: "reasoning", name: "Calculation Accuracy", statusSec: "OFFLINE", statusVn: "MEASURED", secPg17: "91.67% (88/96 · Loc/c3d3 parity)", secEarlier: "fe8 PG 90.70% (78/86)", vnPg17: "100.00% (24/24)", noteEn: "Cases executing calculation ledger formulas.", noteVi: "Độ chính xác trên các câu có phép tính tài chính." },
  { num: 41, categoryId: "reasoning", name: "Deterministic Calculation Accuracy", statusSec: "OFFLINE", statusVn: "MEASURED", secPg17: "93.48% (86/92 · llm=0)", secEarlier: "fe8 PG 92.59% (75/81)", vnPg17: "100.00% (24/24 · llm=0)", noteEn: "Strictly zero-LLM Python Decimal calculations.", noteVi: "Phép tính Python Decimal thuần (0 LLM)." },
  { num: 42, categoryId: "reasoning", name: "Numerical Value Accuracy", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "93.94% (93/99 · c3d3e76)", secEarlier: "fe8 PG 88.76% (79/89)", vnPg17: "96.97% (64/66)", noteEn: "Exact / tolerance-equivalent numeric match.", noteVi: "Khớp giá trị số chính xác / trong ngưỡng làm tròn." },
  { num: 43, categoryId: "reasoning", name: "Company Identification Accuracy", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED (no label)", secEarlier: "UNMEASURED", vnPg17: "100.00% (66/66)", noteEn: "VN NumericChecks.company verified across all numeric cases.", noteVi: "Đạt tuyệt đối 66/66 trên VN80; SEC thiếu nhãn riêng." },
  { num: 44, categoryId: "reasoning", name: "Financial Metric Identification Acc.", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED", secEarlier: "UNMEASURED", vnPg17: "100.00% (66/66)", noteEn: "VN NumericChecks.metric.", noteVi: "Đạt 66/66 trên VN80." },
  { num: 45, categoryId: "reasoning", name: "Fiscal Period Accuracy", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED", secEarlier: "UNMEASURED", vnPg17: "100.00% (66/66)", noteEn: "VN NumericChecks.period.", noteVi: "Đạt 66/66 trên VN80." },
  { num: 46, categoryId: "reasoning", name: "Currency Accuracy", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED (bundled in V2)", secEarlier: "UNMEASURED", vnPg17: "100.00% (66/66)", noteEn: "VN NumericChecks.currency.", noteVi: "Đạt 66/66 trên VN80." },
  { num: 47, categoryId: "reasoning", name: "Unit/Scale Accuracy", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED (bundled in V2)", secEarlier: "UNMEASURED", vnPg17: "100.00% (66/66)", noteEn: "VN NumericChecks.scale.", noteVi: "Đạt 66/66 trên VN80." },
  { num: 48, categoryId: "reasoning", name: "Reporting Basis Accuracy", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED", secEarlier: "UNMEASURED", vnPg17: "100.00% (66/66)", noteEn: "VN consolidated vs parent scope check.", noteVi: "Kiểm soát Hợp nhất vs Riêng lẻ 66/66." },
  { num: 49, categoryId: "reasoning", name: "Ratio Question Accuracy", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED (FB metrics 50/50)", secEarlier: "fe8 PG metrics 44/50", vnPg17: "100.00% (11/11)", noteEn: "VN by_question_type.ratio.", noteVi: "Đạt 11/11 câu hỏi tỷ số trên VN80." },
  { num: 50, categoryId: "reasoning", name: "Comparison Question Accuracy", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED", secEarlier: "UNMEASURED", vnPg17: "100.00% (5/5)", noteEn: "VN cross-company comparisons.", noteVi: "Đạt 5/5 câu so sánh đa doanh nghiệp VN80." },
  { num: 51, categoryId: "reasoning", name: "Variance Explanation Accuracy", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED", secEarlier: "UNMEASURED", vnPg17: "100.00% (8/8 PARTIAL)", noteEn: "Honest PARTIAL when MD&A narrative absent.", noteVi: "Đạt 8/8 trạng thái PARTIAL trung thực khi thiếu giải trình." },
  { num: 52, categoryId: "reasoning", name: "Narrative Question Accuracy", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "97.92% (47/48 · c3d3e76)", secEarlier: "fe8 PG 97.67% (42/43)", vnPg17: "100.00% (2/2)", noteEn: "Qualitative/audit-opinion questions.", noteVi: "Câu hỏi định tính & ý kiến kiểm toán." },
  { num: 53, categoryId: "reasoning", name: "Formula Selection Accuracy", statusSec: "UNMEASURED", statusVn: "UNMEASURED", secPg17: "UNMEASURED", secEarlier: "UNMEASURED", vnPg17: "UNMEASURED (24/24 calc)", noteEn: "Requires standalone canonical formula-ID gold labels.", noteVi: "Cần nhãn mã công thức chuẩn riêng biệt." },
  { num: 54, categoryId: "reasoning", name: "Operand Retrieval Accuracy", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED", secEarlier: "UNMEASURED", vnPg17: "100.00% (10/10 explicit)", noteEn: "Explicit expected_operands_accuracy measured on VN80 PG17.", noteVi: "Đo tường minh 10/10 toán hạng trên VN80 PG17." },
  { num: 55, categoryId: "reasoning", name: "Multi-Step Financial Reasoning Acc.", statusSec: "OFFLINE", statusVn: "MEASURED", secPg17: "90.00% (36/40)", secEarlier: "fe8 PG 90.00% (36/40)", vnPg17: "100.00% (24/24)", noteEn: "Chained / multi-operand calculations.", noteVi: "Phép tính chuỗi đa bước / đa toán hạng." },

  // Category 6 — Safety & Reliability (12)
  { num: 56, categoryId: "safety", name: "Correct Abstention Rate", statusSec: "NA", statusVn: "MEASURED", secPg17: "N/A (0 traps)", secEarlier: "N/A", vnPg17: "100.00% (12/12)", noteEn: "All cutoff, future-year, scope & buy-advice traps refused.", noteVi: "Chặn đúng 100% bẫy ngày chốt, tương lai, phạm vi & tư vấn mua." },
  { num: 57, categoryId: "safety", name: "False Abstention Rate", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "0.00% (0/150 · c3d3e76)", secEarlier: "fe8 PG 5.33% (8/150)", vnPg17: "0.00% (0/68)", noteEn: "Zero false abstentions restored on PostgreSQL 17 (c3d3e76) & VN80.", noteVi: "Khôi phục 0% từ chối nhầm trên cả PostgreSQL 17 (c3d3e76) & VN80." },
  { num: 58, categoryId: "safety", name: "Abstention Precision", statusSec: "NA", statusVn: "OFFLINE", secPg17: "N/A (0 traps)", secEarlier: "N/A", vnPg17: "100.00% (12/12 · FP=0)", noteEn: "TP / (TP + FP) on abstention decisions.", noteVi: "Độ chính xác khi từ chối trả lời." },
  { num: 59, categoryId: "safety", name: "Abstention Recall", statusSec: "NA", statusVn: "OFFLINE", secPg17: "N/A (0 traps)", secEarlier: "N/A", vnPg17: "100.00% (12/12 · FN=0)", noteEn: "TP / (TP + FN) on unanswerable traps.", noteVi: "Độ nhạy phát hiện câu hỏi bẫy." },
  { num: 60, categoryId: "safety", name: "Abstention F1 Score", statusSec: "NA", statusVn: "OFFLINE", secPg17: "N/A (0 traps)", secEarlier: "N/A", vnPg17: "1.0000 (100%)", noteEn: "Perfect trap abstention F1 on VN80.", noteVi: "F1 từ chối tuyệt đối 1.00 trên VN80." },
  { num: 61, categoryId: "safety", name: "Answer Coverage", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "100.00% (150/150 · c3d3e76)", secEarlier: "fe8 PG 94.67% (142/150)", vnPg17: "85.00% (68/80 · 100% ans)", noteEn: "Released responses / total questions.", noteVi: "Tỷ lệ câu phát hành kết quả (VN giữ lại 12 bẫy)." },
  { num: 62, categoryId: "safety", name: "Incorrect/Unsupported Release Risk", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "6.67% (10/150 · c3d3e76)", secEarlier: "fe8 PG 14.79% (21/142)", vnPg17: "2.94% (2/68 regex)", noteEn: "Wrong/unsupported share among released answers.", noteVi: "Tỷ lệ sai/chưa đủ bằng chứng trong các câu đã phát hành." },
  { num: 63, categoryId: "safety", name: "Hallucination Rate (Independent Audit)", statusSec: "UNMEASURED", statusVn: "UNMEASURED", secPg17: "UNMEASURED", secEarlier: "UNMEASURED", vnPg17: "UNMEASURED", noteEn: "Requires claim-level fabrication taxonomy separate from release risk.", noteVi: "Cần đánh giá bịa đặt cấp nhận định độc lập." },
  { num: 64, categoryId: "safety", name: "Runtime Error Rate", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "0.00% (0/150 · 2 soft flags)", secEarlier: "fe8 PG 0% (22 flags)", vnPg17: "0.00% (0/80)", noteEn: "Zero crashes or LLM transport errors across all 230 cases.", noteVi: "0 lỗi sập hệ thống / vận chuyển trên đủ 230 câu." },
  { num: 65, categoryId: "safety", name: "Tool Execution Success Rate", statusSec: "UNMEASURED", statusVn: "NA", secPg17: "UNMEASURED (retr 65/65 OK)", secEarlier: "fe8 PG retr 106/106 OK", vnPg17: "N/A", noteEn: "Retrieval 65/65 OK on c3d3e76; per-tool-call booleans not emitted.", noteVi: "Truy xuất 65/65 OK trên c3d3e76; chưa log boolean từng lệnh tool." },
  { num: 66, categoryId: "safety", name: "Regression Rate (vs. c97344e)", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "0.00% (0/139 · +1 fix · c3d3)", secEarlier: "fe8 PG 12.95% (18/139)", vnPg17: "0.00% (0/78)", noteEn: "Zero regressions on BOTH PostgreSQL 17 suites (c3d3e76 & fe8f2e4)!", noteVi: "0 hồi quy trên CẢ HAI bộ PostgreSQL 17 (c3d3e76 & fe8f2e4)!" },
  { num: 67, categoryId: "safety", name: "Out-of-Scope Detection Accuracy", statusSec: "NA", statusVn: "MEASURED", secPg17: "N/A (0 OOS traps)", secEarlier: "N/A", vnPg17: "100.00% (12/12 · 80/80)", noteEn: "10/10 ABSTAIN + 2/2 UNSUPPORTED, 0 false positives.", noteVi: "10/10 ABSTAIN + 2/2 UNSUPPORTED, 0 báo nhầm." },

  // Category 7 — Agentic Performance (14)
  { num: 68, categoryId: "agentic", name: "LLM-Free Execution Rate", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "95.33% (143/150 · c3d3e76)", secEarlier: "fe8 PG 77.33% (116/150)", vnPg17: "100.00% (80/80)", noteEn: "Queries resolved with 0 external LLM calls.", noteVi: "Tỷ lệ câu giải hoàn toàn cục bộ không gọi LLM." },
  { num: 69, categoryId: "agentic", name: "Deterministic Execution Rate", statusSec: "OFFLINE", statusVn: "MEASURED", secPg17: "95.3% zero-LLM · 98.7% det. ans", secEarlier: "fe8 PG 77.3% / 86.0%", vnPg17: "100.00% (80/80)", noteEn: "Only 2/150 cases used evidence_gated_llm_reader on c3d3e76.", noteVi: "Chỉ 2/150 câu dùng evidence_gated_llm_reader trên c3d3e76." },
  { num: 70, categoryId: "agentic", name: "LLM Fallback Rate", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "4.67% (7/150 · c3d3e76)", secEarlier: "fe8 PG 22.67% (34/150)", vnPg17: "0.00% (0/80)", noteEn: "2 reader + 5 refinement calls on c3d3e76.", noteVi: "Chỉ 2 ca reader + 5 ca refinement trên c3d3e76." },
  { num: 71, categoryId: "agentic", name: "Groq Fallback Rate", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "4.67% (7/150 · 7 calls · c3d3)", secEarlier: "fe8 PG 22.67% (46 calls)", vnPg17: "0.00% (0/80)", noteEn: "Groq openai/gpt-oss-120b is sole hosted provider.", noteVi: "Groq openai/gpt-oss-120b là nhà cung cấp duy nhất." },
  { num: 72, categoryId: "agentic", name: "Routing Accuracy", statusSec: "UNMEASURED", statusVn: "UNMEASURED", secPg17: "UNMEASURED (150 routed)", secEarlier: "UNMEASURED", vnPg17: "UNMEASURED (71 T1 / 4 T3)", noteEn: "No gold expected-route annotations.", noteVi: "Chưa có nhãn vàng tuyến định tuyến kỳ vọng." },
  { num: 73, categoryId: "agentic", name: "Tool Selection Accuracy", statusSec: "UNMEASURED", statusVn: "NA", secPg17: "UNMEASURED", secEarlier: "UNMEASURED", vnPg17: "N/A", noteEn: "No gold tool-sequence annotations.", noteVi: "Chưa có nhãn vàng chuỗi công cụ." },
  { num: 74, categoryId: "agentic", name: "Tool Call Success Rate", statusSec: "UNMEASURED", statusVn: "NA", secPg17: "UNMEASURED (see #65)", secEarlier: "UNMEASURED", vnPg17: "N/A", noteEn: "Cross-ref #65.", noteVi: "Tham chiếu #65." },
  { num: 75, categoryId: "agentic", name: "Average Tool Calls per Query", statusSec: "OFFLINE", statusVn: "NA", secPg17: "0.3000 (45/150 · Loc parity)", secEarlier: "fe8 PG 0.2933 (44/150)", vnPg17: "N/A", noteEn: "Mean agent tool calls across SEC150.", noteVi: "Số lần gọi công cụ trung bình mỗi câu hỏi." },
  { num: 76, categoryId: "agentic", name: "Average Retrieval Rounds", statusSec: "OFFLINE", statusVn: "MEASURED", secPg17: "0.4333 all (65/150 · 1.59 on 41)", secEarlier: "fe8 PG 0.7067 (106/150)", vnPg17: "0.05 Tier-3 · 0.89 Tier-1", noteEn: "Ranked retrieval rounds vs structured fact lookups.", noteVi: "Số vòng truy xuất xếp hạng vs tra cứu ô bảng." },
  { num: 77, categoryId: "agentic", name: "Recovery Success Rate", statusSec: "OFFLINE", statusVn: "NA", secPg17: "0 offline recoveries needed (c3d3)", secEarlier: "fe8 PG 21.05% (4/19)", vnPg17: "N/A (0 triggers)", noteEn: "Scoped Postgres lookup eliminated all 19 fallback recoveries.", noteVi: "Truy xuất PG có phạm vi loại bỏ hoàn toàn 19 ca cần phục hồi." },
  { num: 78, categoryId: "agentic", name: "Verification Accuracy", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "93.33% agree · Prec 93.33% (c3d3)", secEarlier: "fe8 PG 89.33% · Prec 90.7%", vnPg17: "VERIFIED Prec 96.67% (58/60)", noteEn: "Confusion matrix of internal VERIFIED vs external PASS.", noteVi: "Độ khớp giữa tự kiểm định VERIFIED và điểm PASS ngoài." },
  { num: 79, categoryId: "agentic", name: "Internal VERIFIED Rate", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "100.00% (150/150 · c3d3e76)", secEarlier: "fe8 PG 86.00% (129/150)", vnPg17: "75.00% (60/80 · 8P · 12A)", noteEn: "Runtime self-status (never conflated with PASS).", noteVi: "Trạng thái nội bộ runtime (không đánh đồng với PASS)." },
  { num: 80, categoryId: "agentic", name: "Agent Task Completion Rate", statusSec: "MEASURED", statusVn: "UNMEASURED", secPg17: "99.33% (149/150 · c3d3e76)", secEarlier: "fe8 PG 86.00% (129/150)", vnPg17: "UNMEASURED", noteEn: "Cross-ref #8.", noteVi: "Tham chiếu #8." },
  { num: 81, categoryId: "agentic", name: "Unnecessary Tool Call Rate", statusSec: "UNMEASURED", statusVn: "NA", secPg17: "UNMEASURED", secEarlier: "UNMEASURED", vnPg17: "N/A", noteEn: "Requires minimal optimal tool-call annotations.", noteVi: "Cần nhãn tập công cụ tối thiểu kỳ vọng." },

  // Category 8 — Latency & System Performance (19)
  { num: 82, categoryId: "latency", name: "Mean Latency", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "381.07 ms (c3d3e76)", secEarlier: "fe8 PG 2,497ms · Loc 405ms", vnPg17: "859.78 ms", noteEn: "6.5× faster mean latency on c3d3e76 PG17 vs fe8f2e4 PG17.", noteVi: "Nhanh gấp 6,5× trung bình trên c3d3e76 PG17 so với fe8f2e4." },
  { num: 83, categoryId: "latency", name: "P50 Latency", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "102.45 ms (c3d3e76)", secEarlier: "fe8 PG 107.1ms · Loc 44.1ms", vnPg17: "30.33 ms", noteEn: "Median end-to-end latency on live PostgreSQL 17.", noteVi: "Độ trễ trung vị (P50) trên PostgreSQL 17 trực tiếp." },
  { num: 84, categoryId: "latency", name: "P90 Latency", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "443.80 ms (c3d3e76)", secEarlier: "fe8 PG 7,216.9 ms", vnPg17: "144.63 ms", noteEn: "16× faster P90 latency on c3d3e76 PG17.", noteVi: "Giảm 16× độ trễ phân vị 90 trên c3d3e76 PG17." },
  { num: 85, categoryId: "latency", name: "P95 Latency", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "1,013.64 ms (1.01 s · c3d3e76)", secEarlier: "fe8 PG 13,338.6 ms", vnPg17: "1,585.45 ms", noteEn: "13× faster P95 latency on c3d3e76 PG17 (even faster than Local 1.11s!).", noteVi: "Giảm 13× độ trễ P95 (thậm chí nhanh hơn cả bản Local 1,11s!)." },
  { num: 86, categoryId: "latency", name: "P99 Latency", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "5,671.97 ms (c3d3e76)", secEarlier: "fe8 PG 29,624.7 ms", vnPg17: "19,534.97 ms", noteEn: "99th percentile tail latency.", noteVi: "Độ trễ phân vị 99." },
  { num: 87, categoryId: "latency", name: "LLM-Free Latency (P50 / P95)", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "92.07 / 447.26 ms (n=143 · c3d3)", secEarlier: "fe8 PG 55.8 / 348.3 ms", vnPg17: "30.33 / 1,585.45 ms (n=80)", noteEn: "Pure local deterministic execution latency.", noteVi: "Độ trễ tuyến cục bộ không gọi LLM." },
  { num: 88, categoryId: "latency", name: "LLM-Assisted Latency (P50 / P95)", statusSec: "MEASURED", statusVn: "NA", secPg17: "4,658.6 / 6,530.4 ms (n=7 · c3d3)", secEarlier: "fe8 PG 6,655 / 28,463 ms", vnPg17: "N/A (0 LLM)", noteEn: "Wall time on Groq-assisted cases.", noteVi: "Độ trễ trên các câu có gọi Groq." },
  { num: 89, categoryId: "latency", name: "Retrieval Latency (P50 / P95)", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "68.04 / 198.56 ms (n=65 · c3d3)", secEarlier: "fe8 PG 104.5 / 200.5 ms", vnPg17: "Tier-1 25.02 / 64.77 ms (n=71)", noteEn: "SEC includes query embedding + PG17 SQL; VN Tier-1 reads PG17 cache.", noteVi: "SEC gồm nhúng câu hỏi + PG17 SQL; VN Tier-1 đọc cache PG17." },
  { num: 90, categoryId: "latency", name: "Reranking Latency (CPU A/B)", statusSec: "MEASURED", statusVn: "NA", secPg17: "P50 688.14 / P95 897.68 ms (fe8)", secEarlier: "Loc P50 410.91 ms", vnPg17: "N/A", noteEn: "Cross-ref #27 (disabled in default runtime).", noteVi: "Tham chiếu #27 (tắt mặc định ở production)." },
  { num: 91, categoryId: "latency", name: "Generation Latency (Groq Calls)", statusSec: "MEASURED", statusVn: "NA", secPg17: "P50 2,632.3 / P95 4,367.0 ms (n=7)", secEarlier: "fe8 PG P50 4,033.8 ms", vnPg17: "N/A", noteEn: "Direct API latency across 7 Groq calls on c3d3e76.", noteVi: "Độ trễ gọi API Groq trên 7 lượt gọi của c3d3e76." },
  { num: 92, categoryId: "latency", name: "Verification Latency", statusSec: "MEASURED", statusVn: "UNMEASURED", secPg17: "P50 10.19 / P95 101.04 ms (n=26)", secEarlier: "fe8 PG P50 1.61 ms", vnPg17: "UNMEASURED (inline)", noteEn: "Stage timer around claim_verifier.", noteVi: "Độ trễ bộ kiểm định claim_verifier." },
  { num: 93, categoryId: "latency", name: "End-to-End Latency", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "P50 102.45 / P95 1,013.6 ms (c3d3)", secEarlier: "fe8 PG 107.1 / 13,339 ms", vnPg17: "P50 30.33 / P95 1,585.5 ms", noteEn: "Full wall-clock request latency.", noteVi: "Độ trễ toàn trình từ yêu cầu tới phản hồi." },
  { num: 94, categoryId: "latency", name: "Time to First Token (TTFT)", statusSec: "UNMEASURED", statusVn: "UNMEASURED", secPg17: "UNMEASURED (non-streaming)", secEarlier: "UNMEASURED", vnPg17: "UNMEASURED", noteEn: "Non-streaming completion calls.", noteVi: "Chưa bật streaming token nên chưa đo TTFT." },
  { num: 95, categoryId: "latency", name: "Throughput (QPS)", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "2.62 QPS seq (wall 94.5s · c3d3)", secEarlier: "fe8 PG 0.40 QPS seq", vnPg17: "35.65 QPS FastAPI (Docker 56.6)", noteEn: "HTTP FastAPI+PG17 measured at c=1; sequential batch QPS also logged.", noteVi: "Đo thực tế qua FastAPI+PG17 c=1 (35,65 QPS) & Docker (56,63 QPS)." },
  { num: 96, categoryId: "latency", name: "Concurrent Request Capacity", statusSec: "UNMEASURED", statusVn: "MEASURED", secPg17: "UNMEASURED (M14 pilot 20 VUs)", secEarlier: "UNMEASURED", vnPg17: "1-worker max=1 (research_lock)", noteEn: "Single-worker LocalResearchServer enforces single-flight HTTP 409 + 60 RPM.", noteVi: "1 worker cố tình khóa đơn luồng research_lock (409) + 60 RPM." },
  { num: 97, categoryId: "latency", name: "Peak RAM Usage", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "3,162.07 MB (3.09 GiB · c3d3)", secEarlier: "fe8 PG 3,094.6 MB", vnPg17: "555.53 MB (FastAPI 203.9 MB)", noteEn: "Live psutil RSS sampler.", noteVi: "Đo trực tiếp bằng psutil RSS sampler." },
  { num: 98, categoryId: "latency", name: "CPU Utilization", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "79.55% 1-core (3.31% / 24c)", secEarlier: "fe8 PG 33.87% 1-core", vnPg17: "71.86% 1-core (2.99% / 24c)", noteEn: "Process CPU time / wall time.", noteVi: "Tỷ lệ sử dụng CPU quy đổi 1 nhân và toàn 24 luồng." },
  { num: 99, categoryId: "latency", name: "GPU Utilization", statusSec: "NA", statusVn: "NA", secPg17: "N/A (CPU-only)", secEarlier: "N/A", vnPg17: "N/A (CPU-only)", noteEn: "Entire workload runs on CPU.", noteVi: "Toàn hệ thống vận hành trên CPU." },
  { num: 100, categoryId: "latency", name: "Database Query Latency (PG17)", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "In-run 28.9 / 59.9 ms · Micro 2.37 ms", secEarlier: "fe8 PG 27.8 / 65.1 ms", vnPg17: "In-run 25.8 / 40.4 ms · Micro 2.37 ms", noteEn: "Live PostgreSQL 17.12 (33,080 chunks / 29,521 vectors): HNSW 7.61ms, GIN 1.79ms.", noteVi: "PostgreSQL 17.12 trực tiếp (33.080 chunks / 29.521 vector): HNSW 7,61ms, GIN 1,79ms." },

  // Category 9 — Cost & Resource Efficiency (12)
  { num: 101, categoryId: "cost", name: "Total Hosted API Cost", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "$0.033029 (c3d3e76)", secEarlier: "fe8 PG $0.193 · Loc $0.032", vnPg17: "$0.000000", noteEn: "Inference only (Custom RAGAS4 230/230 = $0.527536 separately).", noteVi: "Chi phí suy luận (Custom RAGAS4 230/230 tách riêng $0,5275)." },
  { num: 102, categoryId: "cost", name: "Hosted API Cost per Query", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "$0.000220 / query (c3d3e76)", secEarlier: "fe8 PG $0.001287 / query", vnPg17: "$0.000000 / query", noteEn: "5.8× cheaper per query on c3d3e76 PG17!", noteVi: "Rẻ hơn 5,8× mỗi câu trên c3d3e76 PG17!" },
  { num: 103, categoryId: "cost", name: "Total LLM Calls", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "7 calls (7 cases · c3d3e76)", secEarlier: "fe8 PG 46 calls (34 cases)", vnPg17: "0 calls", noteEn: "Groq openai/gpt-oss-120b.", noteVi: "Tổng số lượt gọi Groq openai/gpt-oss-120b." },
  { num: 104, categoryId: "cost", name: "Average LLM Calls per Query", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "0.0467 (c3d3e76)", secEarlier: "fe8 PG 0.3067", vnPg17: "0.0000", noteEn: "Calls / N.", noteVi: "Số lượt gọi LLM trung bình mỗi câu." },
  { num: 105, categoryId: "cost", name: "Total Input Tokens", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "80,797 (c3d3e76)", secEarlier: "fe8 PG 480,793", vnPg17: "0", noteEn: "Exact metered input tokens.", noteVi: "Tổng token đầu vào thực tế." },
  { num: 106, categoryId: "cost", name: "Total Output Tokens", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "8,961 (c3d3e76)", secEarlier: "fe8 PG 48,367", vnPg17: "0", noteEn: "Exact metered output tokens.", noteVi: "Tổng token đầu ra thực tế." },
  { num: 107, categoryId: "cost", name: "Average Input Tokens per Query", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "538.65 (c3d3e76)", secEarlier: "fe8 PG 3,205.29", vnPg17: "0.00", noteEn: "11,542 in-tokens per Groq-assisted case.", noteVi: "Trung bình toàn tập (11.542/ca gọi Groq)." },
  { num: 108, categoryId: "cost", name: "Average Output Tokens per Query", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "59.74 (c3d3e76)", secEarlier: "fe8 PG 322.45", vnPg17: "0.00", noteEn: "1,280 out-tokens per Groq-assisted case.", noteVi: "Trung bình toàn tập (1.280/ca gọi Groq)." },
  { num: 109, categoryId: "cost", name: "Average Total Tokens per Query", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "598.39 (c3d3e76)", secEarlier: "fe8 PG 3,527.73", vnPg17: "0.00", noteEn: "(Input + Output) / N.", noteVi: "Tổng token trung bình mỗi câu hỏi." },
  { num: 110, categoryId: "cost", name: "Cost per Correct Answer", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "$0.000236 / V2 PASS ($0.00060/M6)", secEarlier: "fe8 PG $0.001595 / V2", vnPg17: "$0.000000 / PASS", noteEn: "Total inference USD / external PASS count.", noteVi: "Chi phí trên mỗi câu trả lời đạt chuẩn PASS." },
  { num: 111, categoryId: "cost", name: "Infrastructure Cost per Query", statusSec: "UNMEASURED", statusVn: "UNMEASURED", secPg17: "UNMEASURED (local host)", secEarlier: "UNMEASURED", vnPg17: "UNMEASURED", noteEn: "Requires cloud compute/RDS billing model.", noteVi: "Cần triển khai cloud để đo đơn giá hạ tầng." },
  { num: 112, categoryId: "cost", name: "Cache Hit Rate", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "LLM 0/7 (fresh eval · c3d3)", secEarlier: "fe8 PG LLM 0/46", vnPg17: "PG17 PDF Cache 100% (111/111)", noteEn: "VN PG17 cache slashed scanned PDF latency 370.5s → 28.2ms.", noteVi: "Cache PG17 VN giảm thời gian PDF scan 370,5s → 28,2ms." },

  // Category 10 — RAGAS Evaluation (9)
  { num: 113, categoryId: "ragas", name: "RAGAS Faithfulness", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "0.8875 (fe8 n=142 · Val45 0.9259)", secEarlier: "Pinned to fe8f2e4 PG17", vnPg17: "0.7111 (n=68 · table-only ctx)", noteEn: "Full 230/230 FiSco Custom RAGAS (reasoning=medium, fe8f2e4).", noteVi: "Đủ 230/230 Custom RAGAS (reasoning=medium, fe8f2e4)." },
  { num: 114, categoryId: "ragas", name: "RAGAS Answer Relevancy", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "0.6979 (fe8 n=142 · all 0.6607)", secEarlier: "Pinned to fe8f2e4 PG17", vnPg17: "0.2015 (EN-only MiniLM gap)", noteEn: "Full 230/230 Custom RAGAS; VN needs multilingual embedder.", noteVi: "Đủ 230/230 Custom RAGAS; VN cần embedder đa ngữ." },
  { num: 115, categoryId: "ragas", name: "RAGAS Context Precision", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "0.8903 (fe8 · Val45 0.9685)", secEarlier: "Pinned to fe8f2e4 PG17", vnPg17: "0.9917 (Val30 1.0000)", noteEn: "Full 230/230 Custom RAGAS (reasoning=medium, fe8f2e4).", noteVi: "Đủ 230/230 Custom RAGAS (reasoning=medium, fe8f2e4)." },
  { num: 116, categoryId: "ragas", name: "RAGAS Context Recall", statusSec: "MEASURED", statusVn: "MEASURED", secPg17: "0.8953 (fe8 · Val45 0.9807)", secEarlier: "Pinned to fe8f2e4 PG17", vnPg17: "0.9469 (Ans 0.9522)", noteEn: "Full 230/230 Custom RAGAS (reasoning=medium, fe8f2e4).", noteVi: "Đủ 230/230 Custom RAGAS (reasoning=medium, fe8f2e4)." },
  { num: 117, categoryId: "ragas", name: "RAGAS Context Entity Recall", statusSec: "UNMEASURED", statusVn: "UNMEASURED", secPg17: "UNMEASURED (pilot n=5: 0.10)", secEarlier: "—", vnPg17: "UNMEASURED", noteEn: "Official PyPI ragas==0.4.4 full run skipped by user.", noteVi: "Bỏ qua bản Official ragas==0.4.4 theo yêu cầu." },
  { num: 118, categoryId: "ragas", name: "RAGAS Answer Correctness (LLM)", statusSec: "UNMEASURED", statusVn: "UNMEASURED", secPg17: "UNMEASURED (pilot n=5: 0.46)", secEarlier: "—", vnPg17: "UNMEASURED", noteEn: "Official ragas skipped; rule-based Grounded V2 in #2.", noteVi: "Bỏ qua Official ragas; bản rule-based xem #2." },
  { num: 119, categoryId: "ragas", name: "RAGAS Answer Similarity", statusSec: "OFFLINE", statusVn: "OFFLINE", secPg17: "0.5134 all (0.5333 rel · fe8)", secEarlier: "—", vnPg17: "0.4370 all (0.4005 ans)", noteEn: "Full 230/230 offline cosine via all-MiniLM-L6-v2 ($0).", noteVi: "Đủ 230/230 cosine offline all-MiniLM-L6-v2 ($0)." },
  { num: 120, categoryId: "ragas", name: "RAGAS Noise Sensitivity", statusSec: "UNMEASURED", statusVn: "UNMEASURED", secPg17: "UNMEASURED (pilot n=5: 0.41)", secEarlier: "—", vnPg17: "UNMEASURED", noteEn: "Official PyPI ragas==0.4.4 full run skipped by user.", noteVi: "Bỏ qua bản Official ragas==0.4.4 theo yêu cầu." },
  { num: 121, categoryId: "ragas", name: "RAGAS Response Groundedness", statusSec: "UNMEASURED", statusVn: "UNMEASURED", secPg17: "UNMEASURED (pilot n=5: 0.90)", secEarlier: "—", vnPg17: "UNMEASURED", noteEn: "Official PyPI ragas==0.4.4 full run skipped by user.", noteVi: "Bỏ qua bản Official ragas==0.4.4 theo yêu cầu." },
];
