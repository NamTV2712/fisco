import { useState } from "react";
import { ArrowRight } from "lucide-react";
import {
  CHANGELOG_ENTRIES,
  DEPLOYMENT_SURFACES,
  DOCS_ARTICLES,
  FINANCIAL_GLOSSARY,
  SYNTHETIC_EXAMPLES,
} from "@/data/content";
import { type Lang, tr } from "@/lib/i18n";
import { type VnSourceItem, type VnTop50Company, type WorkspaceInfo } from "@/lib/api";
import { Badge, Button, Input, Panel } from "@/components/ui/primitives";
import { AnimatedSwap, SegmentedPill } from "@/components/ArcMotion";
import { ArchitectureExplorer } from "@/features/ArchitectureExplorer";
import { SpotlightPanel } from "./PublicHeader";

/* =========================== ARCHITECTURE PAGE =========================== */
export function ArchitecturePage({ lang, onNavigate }: { lang: Lang; onNavigate: (r: string) => void }) {
  return <ArchitectureExplorer lang={lang} onNavigate={onNavigate} />;
}


/* =========================== COVERAGE, EXAMPLES, DOCS, GLOSSARY, ABOUT =========================== */
export function CoveragePage({
  lang,
  workspace,
  vnSources,
  vnTop50,
  onNavigate,
}: {
  lang: Lang;
  workspace: WorkspaceInfo | null;
  vnSources: VnSourceItem[];
  vnTop50: VnTop50Company[];
  onNavigate: (r: string) => void;
}) {
  const isVi = lang === "vi";
  return (
    <div className="max-w-[1280px] mx-auto px-6 pt-10 space-y-8">
      <div className="flex items-end justify-between flex-wrap gap-4">
        <div className="max-w-[760px] space-y-2">
          <Badge tone="brand">{tr(lang, "navCoverage")}</Badge>
          <h1 className="font-editorial text-[36px] font-bold tracking-tight">
            {isVi ? "Phạm vi dữ liệu thực tế & Kiến trúc triển khai" : "Live Data Coverage & Deployment Surfaces"}
          </h1>
          <p className="text-sm text-[var(--ink-secondary)] leading-relaxed m-0">
            {isVi
              ? "Kiểm tra trực tiếp kho tài liệu cục bộ đang nạp trên máy chủ hiện tại cùng các chế độ vận hành hỗ trợ."
              : "Inspect live local inventory loaded in this server session alongside supported execution and storage modes."}
          </p>
        </div>
        <Button variant="primary" size="sm" onClick={() => onNavigate("/workspace/documents")}>
          {tr(lang, "wsDocuments")} <ArrowRight className="w-3.5 h-3.5" />
        </Button>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {[
          [isVi ? "Tài liệu SEC cục bộ" : "Local SEC filings", String(workspace?.documents ?? 0)],
          [isVi ? "Báo cáo VN sẵn có" : "Vietnamese PDF reports", String(vnSources.length)],
          [isVi ? "Danh mục HOSE Top 50" : "VN HOSE Top-50 catalog", String(vnTop50.length)],
          ["Live SEC EDGAR", workspace?.live_sec_enabled ? (isVi ? "Đã bật" : "Enabled") : (isVi ? "Tắt (ngoại tuyến)" : "Disabled (offline)")],
        ].map(([k, v]) => (
          <Panel key={k} className="p-5">
            <div className="text-xs text-[var(--ink-muted)]">{k}</div>
            <div className="text-2xl font-bold font-mono-code tabular-nums text-[var(--ink-primary)] mt-1">{v}</div>
          </Panel>
        ))}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        {DEPLOYMENT_SURFACES.map((s) => (
          <Panel key={s.id} className="p-6 space-y-2.5">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <h2 className="text-base font-bold text-[var(--ink-primary)]">{isVi ? s.titleVi : s.titleEn}</h2>
              <Badge tone="brand">{s.badge}</Badge>
            </div>
            <p className="text-sm text-[var(--ink-secondary)] leading-relaxed m-0">{isVi ? s.descVi : s.descEn}</p>
            <div className="pt-2 font-mono-code text-xs text-[var(--ink-muted)]">{s.meta}</div>
          </Panel>
        ))}
      </div>
    </div>
  );
}

export function ExamplesPage({ lang, onTryQuestion }: { lang: Lang; onTryQuestion: (q: string, sourceMode?: string) => void }) {
  const isVi = lang === "vi";
  const [cat, setCat] = useState("All");
  const cats = ["All", ...Array.from(new Set(SYNTHETIC_EXAMPLES.map((e) => e.category)))];
  const filtered = cat === "All" ? SYNTHETIC_EXAMPLES : SYNTHETIC_EXAMPLES.filter((e) => e.category === cat);

  return (
    <div className="max-w-[1280px] mx-auto px-6 pt-10 space-y-6">
      <div className="max-w-[780px] space-y-2">
        <Badge tone="brand">{tr(lang, "navExamples")}</Badge>
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">
          {isVi ? "12 tình huống nghiên cứu tài chính minh họa" : "12 Illustrated Financial Research Examples"}
        </h1>
        <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">
          {isVi
            ? "Mọi thẻ bên dưới dùng doanh nghiệp tổng hợp được gắn nhãn rõ ràng để minh họa cấu trúc trình bày số liệu, công thức Decimal và từ chối khi thiếu bằng chứng. Nhấn 'Thử trong Workspace' để chạy trên hồ sơ thật."
            : "All cards use clearly labeled synthetic issuers to demonstrate tabular layout, Decimal formulas, and fail-closed abstention without touching benchmark datasets. Click 'Try in Workspace' to execute on live filings."}
        </p>
      </div>

      <SegmentedPill
        ariaLabel={isVi ? "Lọc nhóm ví dụ" : "Filter example category"}
        size="xs"
        wrap
        value={cat}
        onChange={setCat}
        options={cats.map((c) => ({ value: c, label: c }))}
      />

      <AnimatedSwap swapKey={cat} direction="y">
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {filtered.map((ex) => (
            <SpotlightPanel key={ex.id} className="p-5 flex flex-col justify-between gap-4">
              <div className="space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <Badge tone={ex.market === "VN" ? "positive" : "brand"}>{ex.category}</Badge>
                  <span className="text-xs font-mono-code text-[var(--ink-muted)]">{ex.period}</span>
                </div>
                <h2 className="text-base font-bold text-[var(--ink-primary)]">{isVi ? ex.titleVi : ex.titleEn}</h2>
                <p className="text-xs text-[var(--ink-muted)] m-0">{ex.company} · {ex.document}</p>
                <div className="p-3.5 rounded-[9px] bg-[var(--bg-subtle)] border border-[var(--border-default)]">
                  <div className="text-xl font-bold tabular-nums text-[var(--ink-primary)]">{ex.headlineValue}</div>
                  <div className="text-xs text-[var(--ink-secondary)] mt-0.5 leading-relaxed">{isVi ? ex.answerVi : ex.answerEn}</div>
                </div>
                <div className="font-mono-code text-[11.5px] text-[var(--ink-muted)]">{ex.formula}</div>
              </div>
              <div className="flex items-center justify-between gap-2 pt-2.5 border-t border-[var(--border-default)]">
                <span className="text-[11px] text-[var(--ink-muted)]">{isVi ? ex.limitationVi : ex.limitationEn}</span>
                <Button variant="secondary" size="sm" onClick={() => onTryQuestion(ex.templateQuestion, ex.market === "VN" ? "vn_filings" : "frozen")}>
                  {isVi ? "Thử trong Workspace" : "Try in Workspace"}
                </Button>
              </div>
            </SpotlightPanel>
          ))}
        </div>
      </AnimatedSwap>
    </div>
  );
}

export function DocsPage({ lang, onTryQuestion }: { lang: Lang; onTryQuestion: (q: string, sourceMode?: string) => void }) {
  const isVi = lang === "vi";
  return (
    <div className="max-w-[1040px] mx-auto px-6 pt-10 space-y-6">
      <div className="space-y-2">
        <Badge tone="brand">{tr(lang, "navDocs")}</Badge>
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navDocs")}</h1>
      </div>
      <div className="space-y-5">
        {DOCS_ARTICLES.map((art) => (
          <Panel key={art.id} className="p-6 space-y-3">
            <Badge tone="brand">{isVi ? art.groupVi : art.groupEn}</Badge>
            <h2 className="text-xl font-bold">{isVi ? art.titleVi : art.titleEn}</h2>
            <p className="text-sm text-[var(--ink-secondary)] leading-relaxed m-0">{isVi ? art.summaryVi : art.summaryEn}</p>
            <ol className="list-decimal pl-5 space-y-1 text-sm text-[var(--ink-primary)]">
              {(isVi ? art.stepsVi : art.stepsEn).map((st) => <li key={st}>{st}</li>)}
            </ol>
            <div className="text-xs text-[var(--warning)]">{isVi ? "Lưu ý: " : "Common pitfall: "}{isVi ? art.pitfallVi : art.pitfallEn}</div>
            <Button variant="secondary" size="sm" onClick={() => onTryQuestion(art.example)}>
              {isVi ? "Mở ví dụ này trong Workspace" : "Try this example in Workspace"}
            </Button>
          </Panel>
        ))}
      </div>
    </div>
  );
}

export function GlossaryPage({ lang }: { lang: Lang }) {
  const isVi = lang === "vi";
  const [q, setQ] = useState("");
  const rows = FINANCIAL_GLOSSARY.filter((g) => !q.trim() || `${g.termEn} ${g.termVi} ${g.abbr} ${g.formula}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="max-w-[1040px] mx-auto px-6 pt-10 space-y-6">
      <div className="flex items-end justify-between gap-4 flex-wrap">
        <div className="space-y-2">
          <Badge tone="brand">{tr(lang, "navGlossary")}</Badge>
          <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navGlossary")}</h1>
        </div>
        <div className="w-72">
          <Input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={isVi ? "Tìm chỉ tiêu tài chính…" : "Filter financial metrics…"} />
        </div>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {rows.map((g) => (
          <Panel key={g.abbr} className="p-5 space-y-2">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold">{isVi ? g.termVi : g.termEn}</h2>
              <Badge tone="brand">{g.abbr}</Badge>
            </div>
            <p className="text-sm text-[var(--ink-secondary)] m-0">{isVi ? g.defVi : g.defEn}</p>
            <div className="px-3 py-1.5 rounded bg-[var(--bg-subtle)] font-mono-code text-xs text-[var(--ink-primary)]">{g.formula}</div>
          </Panel>
        ))}
      </div>
    </div>
  );
}

export function AboutPrivacyChangelogPage({ mode, lang }: { mode: "about" | "privacy" | "changelog"; lang: Lang }) {
  const isVi = lang === "vi";
  if (mode === "changelog") {
    return (
      <div className="max-w-[920px] mx-auto px-6 pt-10 space-y-6">
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navChangelog")}</h1>
        <div className="space-y-5">
          {CHANGELOG_ENTRIES.map((entry) => (
            <Panel key={entry.date} className="p-6 space-y-3">
              <Badge tone="brand">{entry.date}</Badge>
              <h2 className="text-xl font-bold">{isVi ? entry.titleVi : entry.titleEn}</h2>
              <ul className="list-disc pl-5 space-y-1.5 text-sm text-[var(--ink-secondary)]">
                {(isVi ? entry.itemsVi : entry.itemsEn).map((i) => <li key={i}>{i}</li>)}
              </ul>
            </Panel>
          ))}
        </div>
      </div>
    );
  }
  if (mode === "privacy") {
    return (
      <div className="max-w-[920px] mx-auto px-6 pt-10 space-y-6">
        <Badge tone="positive">Local-First · CSP Locked</Badge>
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navPrivacy")}</h1>
        <Panel className="p-6 space-y-4 text-sm leading-relaxed text-[var(--ink-secondary)]">
          <p className="m-0">{isVi ? "FiSco chạy theo mô hình cục bộ (local-first): toàn bộ báo cáo cục bộ, tệp PDF/ảnh bạn tải lên (chạy PaddleOCR v5 ngoại tuyến) và lịch sử nghiên cứu được lưu trên máy chủ của bạn hoặc bộ nhớ trình duyệt." : "FiSco operates local-first: frozen filings, uploaded Vietnamese PDFs/photos (processed by offline CPU PaddleOCR v5), and saved research remain on your server and browser storage."}</p>
          <p className="m-0">{isVi ? "Máy chủ áp đặt chính sách bảo mật CSP nghiêm ngặt (default-src 'self'; object-src 'none'; frame-ancestors 'none'), kiểm tra magic byte %PDF- và chỉ lắng nghe trên loopback 127.0.0.1 trong chế độ cá nhân (hoặc OIDC JWT + RBAC + tách tenant ở bản Enterprise Pilot)." : "The local server enforces strict Content-Security-Policy headers (default-src 'self'; object-src 'none'; frame-ancestors 'none'), %PDF- magic checks, and loopback-only binding in single-user mode (or OIDC JWT + RBAC + tenant isolation in Enterprise Pilot)."}</p>
          <p className="m-0">{isVi ? "Khóa API của mô hình suy luận (Groq, khi bật) luôn nằm ở tầng backend; trình duyệt không bao giờ giữ khóa bí mật. Tài liệu tải lên không bao giờ được gửi ra ngoài để huấn luyện mô hình bên thứ ba." : "Provider API keys (when Groq is configured) remain strictly on the backend and are never exposed to browser storage. Uploaded filings are never transmitted to third parties for model training."}</p>
        </Panel>
      </div>
    );
  }
  return (
    <div className="max-w-[920px] mx-auto px-6 pt-10 space-y-6">
      <Badge tone="brand">FiSco · Financial Scope</Badge>
      <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navAbout")}</h1>
      <Panel className="p-6 space-y-4 text-sm leading-relaxed text-[var(--ink-secondary)]">
        <p className="m-0">{isVi ? "FiSco (Financial Scope) được xây dựng để giải quyết một bài toán thực tiễn: các mô hình ngôn ngữ lớn thường tính sai số học, đảo dấu dòng tiền, nhầm kỳ báo cáo hoặc bịa trích dẫn khi đọc BCTC." : "FiSco (Financial Scope) is engineered to solve one concrete problem: unconstrained LLMs frequently miscalculate ratios, flip cash-flow signs, confuse fiscal periods, or fabricate citations when analyzing financial filings."}</p>
        <p className="m-0">{isVi ? "Bốn nguyên tắc thiết kế bất biến: (1) Mọi con số phải gắn bằng chứng gốc (TEXT, TABLE, XBRL hoặc DERIVED_FACT); (2) Phép tính thực hiện hoàn toàn bằng Python Decimal tất định; (3) Thiếu bằng chứng hoặc yêu cầu ngoài phạm vi thì dừng trả lời minh bạch (PARTIAL / ABSTAIN / UNSUPPORTED); (4) Công bố trung thực cả điểm đánh giá lần đầu (Holdout 13/45) lẫn giới hạn nhận dạng bảng scan." : "Four immutable design principles: (1) Every material claim binds to primary evidence (TEXT, TABLE, XBRL, or DERIVED_FACT); (2) Arithmetic runs deterministically in Python Decimal; (3) Incomplete evidence or unsupported exclusions trigger explicit PARTIAL, ABSTAIN, or UNSUPPORTED outcomes; (4) Holdout baselines (13/45) and scan/definition limitations are always disclosed transparently."}</p>
        <p className="m-0 text-xs text-[var(--ink-muted)]">{isVi ? "Lưu ý quan trọng: Kiểm chứng nội bộ giúp giảm mạnh sai sót nhưng vẫn có thể bỏ lỡ cách diễn giải kế toán không phù hợp — luôn nhấp vào thẻ [Source N] để đối chiếu trực tiếp trên báo cáo gốc. FiSco là công cụ nghiên cứu tài liệu, không phải tư vấn đầu tư." : "Important note: Internal verification dramatically lowers errors but cannot replace independent judgment — always inspect the cited primary source via [Source N]. FiSco is research software, not investment advice."}</p>
      </Panel>
    </div>
  );
}
