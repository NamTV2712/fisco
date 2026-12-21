import { useState } from "react";
import { ArrowRight } from "lucide-react";
import { type Lang, tr } from "@/lib/i18n";
import { Badge, Button, Panel } from "@/components/ui/primitives";
import { AnimatedSwap, SegmentedPill } from "@/components/ArcMotion";

/* =========================== VIETNAM VAS PIPELINE =========================== */
export function VietnamPipelinePage({ lang, onTryQuestion }: { lang: Lang; onTryQuestion: (q: string, sourceMode?: string) => void }) {
  const isVi = lang === "vi";
  const [cutoff, setCutoff] = useState<"2024-07-15" | "2024-07-28" | "2024-08-20">("2024-07-28");

  const cutoffMap = {
    "2024-07-15": {
      status: "ABSTAIN",
      tone: "warning" as const,
      title: isVi ? "Chưa có BCTC 6T/2024 được công bố" : "No H1 2024 filing published yet",
      detail: isVi ? "Bản tự lập Q2 công bố ngày 20/07/2024; hệ thống dừng trả lời để tránh nhìn trước tương lai." : "Preliminary Q2 was published 2024-07-20; FiSco abstains to prevent look-ahead leakage.",
      value: "— (ABSTAIN)",
    },
    "2024-07-28": {
      status: "VERIFIED (PRELIMINARY)",
      tone: "brand" as const,
      title: isVi ? "Chọn BCTC Quý 2 tự lập (công bố 20/07/2024)" : "Selected Preliminary Q2 filing (published 2024-07-20)",
      detail: isVi ? "Bản soát xét (12/08/2024) bị loại trừ do phát hành sau mốc ngày chọn." : "Reviewed H1 filing (2024-08-12) is strictly excluded because it post-dates the cutoff.",
      value: "1.420 tỷ đồng",
    },
    "2024-08-20": {
      status: "VERIFIED (REVIEWED)",
      tone: "positive" as const,
      title: isVi ? "Chọn BCTC Soát xét 6T (công bố 12/08/2024)" : "Selected Reviewed H1 filing (published 2024-08-12)",
      detail: isVi ? "Phiên bản soát xét thay thế bản tự lập và phản ánh điều chỉnh kiểm toán -15 tỷ đồng." : "Reviewed filing supersedes preliminary figures and reflects the -15B VND review adjustment.",
      value: "1.405 tỷ đồng",
    },
  };
  const sim = cutoffMap[cutoff];

  return (
    <div className="max-w-[1280px] mx-auto px-6 pt-10 space-y-8">
      <div className="max-w-[780px] space-y-2.5">
        <Badge tone="positive">Vietnam · VAS TT200 · TT49 · TT210 · PaddleOCR v5</Badge>
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navVietnam")}</h1>
        <p className="text-[15px] text-[var(--ink-secondary)] leading-relaxed">
          {isVi
            ? "Bóc tách trực tiếp bảng tài chính chuẩn VAS từ PDF doanh nghiệp, ngân hàng và chứng khoán; hỗ trợ tự kéo HOSE, tải PDF/ảnh chụp chạy PaddleOCR v5 ngoại tuyến, kiểm tra 6 đẳng thức kế toán, khóa Hợp nhất/Riêng lẻ và lưu tọa độ khung ô gốc."
            : "Native and offline PaddleOCR v5 table extraction for Vietnamese VAS statements (TT200, TT49, TT210) with HOSE discovery, PDF/photo uploads, 6 VAS accounting equation checks, Consolidated vs. Separate scope locks, and cropped cell PNGs."}
        </p>
      </div>

      {/* 3 Accounting Regimes */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {[
          {
            code: "TT200 / Corporate",
            forms: "B01-DN · B02-DN · B03-DN",
            title: isVi ? "Doanh nghiệp sản xuất & dịch vụ" : "Corporate & Industrial Issuers",
            desc: isVi
              ? "Đọc mã chỉ tiêu Mã 10 (Doanh thu thuần), Mã 20 (LN gộp), Mã 50/60 (LNTT/LNST) trên BCTC doanh nghiệp như FPT, VNM, HPG, MWG."
              : "Maps VAS line codes 10 (Net Revenue), 20 (Gross Profit), 50/60 (PBT/Net Income) across corporate filings such as FPT, VNM, HPG, and MWG.",
          },
          {
            code: "TT49 / Banking",
            forms: "B02/TCTD · B03/TCTD",
            title: isVi ? "Ngân hàng thương mại" : "Commercial Banks",
            desc: isVi
              ? "Hỗ trợ Thu nhập lãi thuần (NII), Tổng thu nhập hoạt động, CIR và Lợi nhuận trước thuế (VCB vs TCB); chủ động chặn so sánh sai 'Doanh thu thuần' trên ngân hàng."
              : "Supports Net Interest Income (NII), CIR, and Pre-Tax Profit (e.g., VCB vs. TCB); actively blocks incompatible corporate 'net revenue' bank comparisons.",
          },
          {
            code: "TT210 / Securities",
            forms: "B01-CTCK · B02-CTCK",
            title: isVi ? "Công ty chứng khoán" : "Brokerage & Securities Firms",
            desc: isVi
              ? "Xử lý cấu trúc tài sản FVTPL, cho vay margin, doanh thu môi giới & tự doanh theo Thông tư 210/334 kèm ảnh cắt ô đối chiếu."
              : "Handles FVTPL assets, margin lending balances, and brokerage/proprietary income structures under Circular 210/334 with cropped cell proofs.",
          },
        ].map((reg) => (
          <Panel key={reg.code} className="p-5 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <Badge tone="positive">{reg.code}</Badge>
              <span className="font-mono-code text-[11px] text-[var(--ink-muted)]">{reg.forms}</span>
            </div>
            <h2 className="text-base font-bold text-[var(--ink-primary)]">{reg.title}</h2>
            <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">{reg.desc}</p>
          </Panel>
        ))}
      </div>

      {/* Interactive Cutoff Simulator */}
      <Panel className="p-6 space-y-4">
        <div className="flex items-center justify-between flex-wrap gap-3">
          <div>
            <h2 className="text-lg font-bold">{isVi ? "Mô phỏng kiểm soát mốc ngày công bố (Synthetic)" : "Point-in-Time Cutoff Simulator (Synthetic)"}</h2>
            <p className="text-xs text-[var(--ink-muted)] mt-0.5 m-0">
              {isVi ? "Chọn mốc ngày để xem hệ thống thay đổi phiên bản báo cáo hợp lệ (Tự lập vs Soát xét) mà không rò rỉ dữ liệu tương lai." : "Switch knowledge_as_of date to see how version eligibility prevents look-ahead leakage between Preliminary and Reviewed releases."}
            </p>
          </div>
          <SegmentedPill
            ariaLabel={isVi ? "Chọn mốc ngày cutoff" : "Select cutoff date"}
            size="sm"
            value={cutoff}
            onChange={setCutoff}
            options={[
              { value: "2024-07-15", label: "2024-07-15" },
              { value: "2024-07-28", label: "2024-07-28" },
              { value: "2024-08-20", label: "2024-08-20" },
            ]}
          />
        </div>
        <AnimatedSwap swapKey={cutoff} direction="y">
          <div className="p-4 rounded-[10px] bg-[var(--bg-subtle)] border border-[var(--border-default)] flex items-center justify-between gap-4 flex-wrap">
            <div className="space-y-1.5">
              <Badge tone={sim.tone}>{sim.status}</Badge>
              <div className="text-sm font-bold text-[var(--ink-primary)]">{sim.title}</div>
              <p className="text-xs text-[var(--ink-secondary)] m-0">{sim.detail}</p>
            </div>
            <div className="text-2xl font-bold tabular-nums text-[var(--ink-primary)]">{sim.value}</div>
          </div>
        </AnimatedSwap>
        <div className="flex gap-2 flex-wrap">
          <Button variant="primary" size="sm" onClick={() => onTryQuestion("Doanh thu thuần năm 2024 của FPT là bao nhiêu?", "vn_filings")}>
            {isVi ? "Thử FPT FY2024 (BCTC thật)" : "Try real FPT FY2024 lookup"} <ArrowRight className="w-3.5 h-3.5" />
          </Button>
          <Button variant="secondary" size="sm" onClick={() => onTryQuestion("So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB", "vn_filings")}>
            {isVi ? "Thử so sánh VCB vs TCB (TT49)" : "Try VCB vs TCB comparison (TT49)"}
          </Button>
        </div>
      </Panel>

      {/* Scope, OCR & Verbatim Narrative Safeguards */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        <Panel className="p-5 space-y-2.5">
          <h3 className="text-base font-bold">{isVi ? "Quy tắc chống nhầm lẫn phạm vi & kỳ kế toán" : "Scope, Period & Upload Rules"}</h3>
          <ul className="space-y-1.5 text-xs text-[var(--ink-secondary)] list-disc pl-4 m-0 leading-relaxed">
            <li>{isVi ? "Hợp nhất (Consolidated) và Công ty mẹ (Parent) được tách biệt tuyệt đối — không tự thay thế chéo." : "Consolidated and parent-only statements are never cross-substituted."}</li>
            <li>{isVi ? "Phân biệt cột Quý riêng (VD: Q2) với cột Lũy kế 6 tháng (YTD) dù có cùng ngày kết thúc 30/06." : "Separates standalone quarter columns from YTD columns sharing the same period_end date."}</li>
            <li>{isVi ? "Tệp PDF/ảnh tải lên không có ngày công bố phải được chọn tường minh (selected_source_id) và khớp mã doanh nghiệp." : "Undated uploaded PDFs/images require an explicit selected_source_id matching the issuer."}</li>
            <li>{isVi ? "Không tự quy đổi tỷ giá ngoại tệ ngầm; chỉ so sánh trực tiếp các báo cáo cùng đơn vị tiền tệ." : "Performs no silent currency conversion; cross-company math enforces identical currency & scale."}</li>
          </ul>
        </Panel>
        <Panel className="p-5 space-y-2.5">
          <h3 className="text-base font-bold">{isVi ? "PaddleOCR v5 ngoại tuyến & Tìm kiếm thuyết minh" : "Offline PaddleOCR v5 & Narrative Retrieval"}</h3>
          <ul className="space-y-1.5 text-xs text-[var(--ink-secondary)] list-disc pl-4 m-0 leading-relaxed">
            <li>{isVi ? "Ưu tiên đọc văn bản & tọa độ gốc (PyMuPDF ~1–3s); chỉ gọi PaddleOCR v5 trên trang scan hoặc hybrid." : "Reads native text & coordinates first (~1–3s); invokes PaddleOCR v5 strictly on scanned/hybrid pages."}</li>
            <li>{isVi ? "Phát hiện vùng bị bôi đen/che số (_detect_dark_occlusion), quét lại cục bộ các ô độ tin cậy thấp và đối chiếu 6 đẳng thức VAS." : "Detects blacked-out redaction bars, runs bounded re-OCR on low-confidence cells, and verifies 6 VAS equations."}</li>
            <li>{isVi ? "Tìm kiếm thuyết minh kết hợp SQLite FTS5/BM25 với tùy chọn nhúng đa ngôn ngữ E5, yêu cầu khớp nguyên văn đoạn trích." : "Narrative search combines SQLite FTS5/BM25 with optional multilingual E5 embeddings and verbatim quotation matching."}</li>
            <li>{isVi ? "Mọi số liệu đã xác minh trên VN80 đạt 106/106 mở lại tọa độ PDF gốc và ảnh cắt ô PNG." : "All verified VN80 cells achieved 106/106 exact PDF bounding-box reopening and cropped cell PNGs."}</li>
          </ul>
        </Panel>
      </div>
    </div>
  );
}
