import { FileText, Scale, BarChart3, BookOpen } from "lucide-react";
import { type VnSourceItem, type VnTop50Company, type WorkspaceInfo } from "@/lib/api";
import { type Lang, tr } from "@/lib/i18n";
import { Button, Panel } from "@/components/ui/primitives";
import { type HistoryEntry } from "@/components/Overlays";
import { DispositionBadge, ResearchComposer, type ResearchSessionState } from "../WorkspaceResearch";

export function OverviewScreen({
  lang,
  workspace,
  vnSources,
  vnTop50,
  history,
  researchState,
  onChangeResearch,
  onSubmitResearch,
  onStopResearch,
  onReopenHistory,
  onOpenTemplates,
  onOpenTutorial,
  onUploadedPdf,
  onNavigate,
  onToast,
}: {
  lang: Lang;
  workspace: WorkspaceInfo | null;
  vnSources: VnSourceItem[];
  vnTop50: VnTop50Company[];
  history: HistoryEntry[];
  researchState: ResearchSessionState;
  onChangeResearch: (p: Partial<ResearchSessionState>) => void;
  onSubmitResearch: () => void;
  onStopResearch: () => void;
  onReopenHistory: (e: HistoryEntry) => void;
  onOpenTemplates: () => void;
  onOpenTutorial: () => void;
  onUploadedPdf: (id: string) => void;
  onNavigate: (r: string) => void;
  onToast: (m: string) => void;
}) {
  const isVi = lang === "vi";
  const visibleHistory = history;
  return (
    <div className="max-w-[1280px] mx-auto space-y-6">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">{isVi ? "Tổng quan không gian nghiên cứu" : "Research Overview"}</h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1">
            {isVi ? "Tiếp tục phân tích báo cáo tài chính hoặc bắt đầu truy vấn mới có kiểm chứng nguồn." : "Resume verified filing research or launch a new company investigation."}
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={onOpenTutorial}>
          <BookOpen className="w-4 h-4" />
          {isVi ? "Hướng dẫn 8 bước" : "8-step walkthrough"}
        </Button>
      </div>

      <ResearchComposer
        compact
        state={researchState}
        lang={lang}
        workspace={workspace}
        vnSources={vnSources}
        vnTop50={vnTop50}
        onChange={onChangeResearch}
        onSubmit={() => { onNavigate("/workspace/research"); onSubmitResearch(); }}
        onStop={onStopResearch}
        onOpenTemplates={onOpenTemplates}
        onUploadedPdf={onUploadedPdf}
        onToast={onToast}
      />

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {[
          { route: "/workspace/documents", icon: <FileText className="w-5 h-5 text-[var(--brand-accent)]" />, title: isVi ? "Duyệt & tải lên PDF" : "Browse & upload filings", sub: isVi ? `${(workspace?.documents || 0) + vnSources.length} báo cáo sẵn sàng ngoại tuyến` : `${(workspace?.documents || 0) + vnSources.length} local filings ready offline` },
          { route: "/workspace/compare", icon: <Scale className="w-5 h-5 text-[var(--brand-accent)]" />, title: isVi ? "So sánh doanh nghiệp" : "Compare companies", sub: isVi ? "Lưới chỉ tiêu đa quý & xuất Excel" : "Multi-quarter peer grids & Excel export" },
          { route: "/workspace/analysis", icon: <BarChart3 className="w-5 h-5 text-[var(--brand-accent)]" />, title: tr(lang, "wsAnalysis"), sub: isVi ? "Biên LN, kịch bản 5×5, dự báo & redline" : "Margin bridge, 5×5 scenarios, forecast & diff" },
        ].map((card) => (
          <button
            key={card.route}
            type="button"
            onClick={() => onNavigate(card.route)}
            className="p-5 rounded-[12px] border border-[var(--border-default)] bg-[var(--bg-surface)] fisco-card-lift fisco-rim-card text-left space-y-2 cursor-pointer"
          >
            {card.icon}
            <div className="text-sm font-semibold text-[var(--ink-primary)]">{card.title}</div>
            <div className="text-xs text-[var(--ink-muted)]">{card.sub}</div>
          </button>
        ))}
      </div>

      {visibleHistory.length > 0 ? (
        <Panel>
          <div className="px-5 py-3.5 border-b border-[var(--border-default)] flex items-center justify-between">
            <strong className="text-sm">{isVi ? "Tiếp tục nghiên cứu gần đây" : "Continue recent research"}</strong>
            <Button variant="ghost" size="sm" onClick={() => onNavigate("/workspace/library")}>
              {isVi ? "Xem thư viện" : "Open library"}
            </Button>
          </div>
          <div className="p-4 space-y-2">
            {visibleHistory.slice(0, 5).map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => onReopenHistory(item)}
                className="w-full p-3.5 rounded-[8px] border border-[var(--border-default)] hover:border-[var(--brand-accent)] bg-[var(--bg-surface)] text-left flex items-center justify-between gap-4 cursor-pointer"
              >
                <div className="min-w-0 space-y-1">
                  <div className="text-sm font-medium text-[var(--ink-primary)] truncate">{item.title || item.question}</div>
                  <div className="text-xs text-[var(--ink-muted)]">{[item.company, item.period].filter(Boolean).join(" · ")}</div>
                </div>
                <DispositionBadge status={item.status} lang={lang} />
              </button>
            ))}
          </div>
        </Panel>
      ) : (
        <Panel className="p-5 space-y-2">
          <h2 className="text-base font-semibold">{isVi ? "Cách FiSco kiểm chứng mọi con số" : "How source verification works"}</h2>
          <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">
            {isVi
              ? "Mọi kết luận tài chính đều tính bằng số học Decimal và gắn thẻ [Source N]. Nhấn vào trích dẫn để mở trực tiếp trang PDF gốc qua PDF.js ngay cạnh câu trả lời."
              : "Every numerical conclusion runs in exact Decimal arithmetic and attaches clickable [Source N] citations that render the cited PDF page directly beside the answer."}
          </p>
        </Panel>
      )}
    </div>
  );
}
