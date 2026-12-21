import { useState } from "react";
import { Search, Star, Trash2, ExternalLink } from "lucide-react";
import { Api } from "@/lib/api";
import { type Lang, tr } from "@/lib/i18n";
import { Button, Input, Panel } from "@/components/ui/primitives";
import { type HistoryEntry } from "@/components/Overlays";
import { SegmentedPill } from "@/components/ArcMotion";
import { DispositionBadge } from "../WorkspaceResearch";

export function LibraryScreen({
  lang,
  history,
  onReopen,
  onRerun,
  liveSec,
  onTogglePin,
  onDelete,
  onToast,
}: {
  lang: Lang;
  history: HistoryEntry[];
  onReopen: (e: HistoryEntry) => void;
  onRerun: (entry: HistoryEntry) => void;
  liveSec: boolean;
  onTogglePin: (id: string) => void;
  onDelete: (id: string) => void;
  onToast: (m: string) => void;
}) {
  const isVi = lang === "vi";
  const [filter, setFilter] = useState("");
  const [tab, setTab] = useState<"all" | "pinned" | "verified">("all");
  const items = history
    .filter((it) => {
      if (tab === "pinned" && !it.pinned) return false;
      if (tab === "verified" && it.status !== "VERIFIED") return false;
      const q = filter.trim().toLowerCase();
      return !q || `${it.title} ${it.question} ${it.company} ${it.answer}`.toLowerCase().includes(q);
    })
    .sort((a, b) => Number(b.pinned) - Number(a.pinned));

  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsLibrary")}</h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1">
            {isVi ? "Mở lại kết quả đã lưu tức thì mà không cần gọi lại API hay tái tạo câu trả lời." : "Reopen saved research with original answers, formulas, and citations preserved—zero regeneration."}
          </p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          disabled={!items.length}
          onClick={() => {
            const picked = items.filter((x) => x.pinned).length ? items.filter((x) => x.pinned) : items.slice(0, 3);
            Api.exportOnePager({
              title: "FiSco Research Library Brief",
              language: lang,
              summary_items: picked.map((h) => ({ question: h.question, answer: h.answer, status: h.status })),
              sources: picked[0]?.result?.sources || [],
            }).catch((e) => onToast(e.message));
          }}
        >
          <ExternalLink className="w-3.5 h-3.5" /> {tr(lang, "exportOnePager")}
        </Button>
      </div>

      <div className="flex items-center gap-3 flex-wrap">
        <div className="max-w-sm flex-1">
          <Input type="search" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={isVi ? "Tìm trong thư viện…" : "Search saved research…"} />
        </div>
        <SegmentedPill
          ariaLabel={isVi ? "Lọc thư viện" : "Filter library"}
          size="xs"
          value={tab}
          onChange={setTab}
          options={[
            { value: "all", label: isVi ? "Tất cả" : "All" },
            { value: "pinned", label: isVi ? "Đã ghim" : "Pinned" },
            { value: "verified", label: isVi ? "Đã kiểm tra" : "Evidence checked" },
          ]}
        />
      </div>

      {items.length === 0 ? (
        <Panel className="p-12 text-center space-y-2">
          <div className="text-base font-semibold">{isVi ? "Chưa có nghiên cứu nào được lưu" : "No saved research yet"}</div>
          <p className="text-sm text-[var(--ink-muted)]">{isVi ? "Các phiên phân tích hoàn tất sẽ xuất hiện tại đây." : "Completed research sessions are automatically saved locally."}</p>
        </Panel>
      ) : (
        <div className="space-y-3">
          {items.map((item) => (
            <Panel key={item.id} className="p-4 space-y-2">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div className="flex items-center gap-2 text-xs text-[var(--ink-muted)]">
                  <DispositionBadge status={item.status} lang={lang} />
                  <time dateTime={item.savedAt}>{new Date(item.savedAt).toLocaleString(isVi ? "vi-VN" : "en-US")}</time>
                  <span>{[item.company, item.period].filter(Boolean).join(" · ")}</span>
                </div>
                <div className="flex items-center gap-2 flex-wrap">
                  <Button variant={item.pinned ? "accent" : "secondary"} size="sm" onClick={() => onTogglePin(item.id)}>
                    <Star className="w-3.5 h-3.5" /> {item.pinned ? (isVi ? "Đã ghim" : "Pinned") : (isVi ? "Ghim" : "Pin")}
                  </Button>
                  {["ABSTAIN", "UNSUPPORTED", "REJECTED", "PARTIAL"].includes(item.status) && (
                    <Button variant="secondary" size="sm" onClick={() => onRerun(item)}>
                      {item.sourceMode === "vn_filings" && item.selectedVnSourceId ? (isVi ? "Tìm báo cáo cùng kỳ" : "Find another filing")
                        : item.sourceMode === "frozen" && liveSec ? (isVi ? "Tra cứu SEC trực tiếp" : "Try live SEC")
                          : (isVi ? "Chạy lại" : "Run again")}
                    </Button>
                  )}
                  <Button variant="primary" size="sm" onClick={() => onReopen(item)}>{isVi ? "Mở lại" : "Reopen"}</Button>
                  <Button variant="ghost" size="icon" aria-label="Delete" onClick={() => onDelete(item.id)}><Trash2 className="w-4 h-4" /></Button>
                </div>
              </div>
              <div className="text-sm font-semibold text-[var(--ink-primary)]">{item.title || item.question}</div>
              <p className="text-xs text-[var(--ink-secondary)] line-clamp-2">{item.answer.replaceAll("**", "")}</p>
            </Panel>
          ))}
        </div>
      )}
    </div>
  );
}
