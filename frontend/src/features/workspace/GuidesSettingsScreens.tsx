import { BookOpen } from "lucide-react";
import { type WorkspaceInfo } from "@/lib/api";
import { type Lang, tr } from "@/lib/i18n";
import { DOCS_ARTICLES } from "@/data/content";
import { Badge, Button, Panel } from "@/components/ui/primitives";
import { SegmentedPill } from "@/components/ArcMotion";

export function GuidesScreen({
  lang,
  onOpenTutorial,
  onOpenOnboarding,
  onNavigate,
  onTryExample,
}: {
  lang: Lang;
  onOpenTutorial: () => void;
  onOpenOnboarding: () => void;
  onNavigate: (r: string) => void;
  onTryExample: (q: string) => void;
}) {
  const isVi = lang === "vi";
  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsGuides")}</h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1">{isVi ? "13 bài hướng dẫn thực hành, từ điển chỉ tiêu và mô phỏng tương tác." : "13 practical research guides, financial glossary, and synthetic walkthroughs."}</p>
        </div>
        <div className="flex gap-2 flex-wrap">
          <Button variant="primary" size="sm" onClick={onOpenTutorial}><BookOpen className="w-4 h-4" /> {isVi ? "Hướng dẫn 8 bước" : "Launch 8-step tutorial"}</Button>
          <Button variant="secondary" size="sm" onClick={onOpenOnboarding}>{isVi ? "Chạy lại thiết lập ban đầu" : "Restart onboarding"}</Button>
          <Button variant="secondary" size="sm" onClick={() => onNavigate("/docs")}>{tr(lang, "navDocs")}</Button>
          <Button variant="secondary" size="sm" onClick={() => onNavigate("/glossary")}>{tr(lang, "navGlossary")}</Button>
        </div>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {DOCS_ARTICLES.map((art) => (
          <Panel key={art.id} className="p-5 flex flex-col justify-between gap-4">
            <div className="space-y-2">
              <Badge tone="brand">{isVi ? art.groupVi : art.groupEn}</Badge>
              <h2 className="text-base font-semibold">{isVi ? art.titleVi : art.titleEn}</h2>
              <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">{isVi ? art.summaryVi : art.summaryEn}</p>
            </div>
            <Button variant="secondary" size="sm" onClick={() => onTryExample(art.example)}>{isVi ? "Thử ví dụ này" : "Try example"}</Button>
          </Panel>
        ))}
      </div>
    </div>
  );
}

export function SettingsScreen({
  lang,
  theme,
  workspace,
  vnSourcesCount,
  onSetLang,
  onSetTheme,
}: {
  lang: Lang;
  theme: "light" | "dark" | "system";
  workspace: WorkspaceInfo | null;
  vnSourcesCount: number;
  onSetLang: (l: Lang) => void;
  onSetTheme: (t: "light" | "dark" | "system") => void;
}) {
  const isVi = lang === "vi";
  return (
    <div className="max-w-[860px] mx-auto space-y-5">
      <div>
        <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsSettings")}</h1>
        <p className="text-sm text-[var(--ink-muted)] mt-1">{isVi ? "Tùy chỉnh ngôn ngữ, giao diện và kiểm tra trạng thái phiên máy chủ cục bộ." : "Configure language, theme, and inspect active local server capabilities."}</p>
      </div>
      <Panel className="p-5 space-y-5">
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="text-sm font-semibold">{isVi ? "Ngôn ngữ giao diện" : "Interface language"}</div>
            <div className="text-xs text-[var(--ink-muted)]">English / Tiếng Việt</div>
          </div>
          <SegmentedPill
            ariaLabel={isVi ? "Ngôn ngữ giao diện" : "Interface language"}
            size="xs"
            value={lang}
            onChange={onSetLang}
            options={[
              { value: "en", label: "English" },
              { value: "vi", label: "Tiếng Việt" },
            ]}
          />
        </div>
        <div className="flex items-center justify-between gap-4 pt-4 border-t border-[var(--border-default)]">
          <div>
            <div className="text-sm font-semibold">{isVi ? "Chế độ màu" : "Color theme"}</div>
            <div className="text-xs text-[var(--ink-muted)]">{isVi ? "Đồng bộ đầy đủ bảng số liệu, ECharts và PDF.js" : "Synchronized across tables, ECharts, and PDF.js"}</div>
          </div>
          <SegmentedPill
            ariaLabel={isVi ? "Chế độ màu" : "Color theme"}
            size="xs"
            value={theme}
            onChange={onSetTheme}
            options={[
              { value: "light", label: isVi ? "Sáng" : "Light" },
              { value: "dark", label: isVi ? "Tối" : "Dark" },
              { value: "system", label: isVi ? "Hệ thống" : "System" },
            ]}
          />
        </div>
      </Panel>
      <Panel className="p-5 space-y-3">
        <h2 className="text-sm font-semibold">{isVi ? "Năng lực phiên cục bộ hiện tại" : "Active Local Server Capabilities"}</h2>
        <div className="grid grid-cols-3 gap-3">
          {[
            ["Metadata backend", workspace?.metadata_backend || "local"],
            ["Retrieval backend", workspace?.retrieval_backend || "local"],
            ["Live SEC EDGAR", workspace?.live_sec_enabled ? "Enabled" : "Disabled (-LiveSEC)"],
            ["Vietnam VAS + OCR", workspace?.vn_enabled !== false ? `Enabled (${vnSourcesCount} cached · PaddleOCR v5)` : "Disabled"],
            ["Hosted LLM writer", workspace?.answer_model || "Offline ($0)"],
            ["MCP stdio server", "10 financial tools (fisco-sec)"],
          ].map(([k, v]) => (
            <div key={k} className="p-3 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)]">
              <div className="text-[11px] text-[var(--ink-muted)]">{k}</div>
              <div className="text-sm font-semibold font-mono-code mt-0.5">{v}</div>
            </div>
          ))}
        </div>
        <div className="pt-2 border-t border-[var(--border-default)] text-xs text-[var(--ink-secondary)] space-y-1.5">
          <div className="font-semibold text-[var(--ink-primary)]">{isVi ? "Kích hoạt đầy đủ Live SEC, PostgreSQL 17 & MCP:" : "Enable Live SEC EDGAR, PostgreSQL 17 & MCP Server:"}</div>
          <div className="font-mono-code text-[11.5px] p-3 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] space-y-1">
            <div># Live SEC EDGAR + Peer Grids + Scenarios + Forecasts</div>
            <div>.\demo.ps1 -LiveSEC</div>
            <div className="pt-1"># Native 10-Tool MCP Server (Claude Desktop / Cursor / Codex)</div>
            <div>uv run --locked --extra mcp python -m scripts.run_sec_mcp</div>
          </div>
        </div>
      </Panel>
    </div>
  );
}
