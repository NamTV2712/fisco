import React, { useEffect, useRef, useState } from "react";
import { motion, useReducedMotion } from "motion/react";
import * as pdfjsLib from "pdfjs-dist/legacy/build/pdf.mjs";
import * as pdfjsWorker from "pdfjs-dist/legacy/build/pdf.worker.mjs";
import {
  X,
  Copy,
  ExternalLink,
  ChevronLeft,
  ChevronRight,
  ZoomIn,
  ZoomOut,
  FileText,
  ShieldCheck,
  Loader2,
} from "lucide-react";
import { Api, type SourceRecord } from "@/lib/api";
import { type Lang, tr } from "@/lib/i18n";
import { formatLocaleNumber, humanizeCode, safeCropUrl, safeExternalUrl, safeLocalPdfUrl } from "@/lib/utils";
import { Badge, Button, HighlightedExcerpt } from "./ui/primitives";
import { ARC_MOTION } from "./ArcMotion";

// Bind PDF.js worker module directly on globalThis so PDF.js runs 100% offline inside CSP default-src 'self'
// with ZERO external worker URL and ZERO frame-ancestors 'none' iframe errors!
(globalThis as Record<string, unknown>).pdfjsWorker = pdfjsWorker;

interface PdfEvidenceViewerProps {
  sources: SourceRecord[];
  activeIndex: number;
  claimText?: string;
  lang: Lang;
  liveSecEnabled: boolean;
  cutoff?: string;
  onChangeIndex: (idx: number) => void;
  onClose: () => void;
  onToast: (msg: string) => void;
}

export function PdfEvidenceViewer({
  sources,
  activeIndex,
  claimText,
  lang,
  liveSecEnabled,
  cutoff,
  onChangeIndex,
  onClose,
  onToast,
}: PdfEvidenceViewerProps) {
  const src = sources[activeIndex] || sources[0];
  const reduce = useReducedMotion();
  const [widthPx, setWidthPx] = useState(() => {
    if (typeof window === "undefined") return 480;
    return Math.max(380, Math.min(500, Math.floor(window.innerWidth * 0.36)));
  });
  const [resizing, setResizing] = useState(false);
  const [zoom, setZoom] = useState(1.0);
  const [currentPage, setCurrentPage] = useState<number>(src?.page || 1);
  const [numPages, setNumPages] = useState<number>(0);
  const [pdfStatus, setPdfStatus] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [pdfError, setPdfError] = useState<string>("");
  const [secBlocks, setSecBlocks] = useState<{ section_heading?: string; text?: string; excerpt?: string }[] | null>(null);
  const [bboxOverlay, setBboxOverlay] = useState<{ left: number; top: number; width: number; height: number } | null>(null);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const pdfDocRef = useRef<any>(null);
  const loadedUrlRef = useRef<string>("");

  const rawPdfUrl = safeLocalPdfUrl(src?.local_pdf_url || src?.local_url);
  const basePdfPath = rawPdfUrl ? rawPdfUrl.split("#")[0] : null;
  const cropUrl = safeCropUrl(src?.crop_image_url);
  const officialUrl = safeExternalUrl(src?.official_url || src?.url);
  const factsUrl = safeExternalUrl(src?.facts_url);

  // Sync page when switching cited sources
  useEffect(() => {
    setCurrentPage(src?.page && src.page >= 1 ? src.page : 1);
    setBboxOverlay(null);
  }, [src?.id, src?.page]);

  // Load PDF document via same-origin fetch() + PDF.js
  useEffect(() => {
    let cancelled = false;
    if (!basePdfPath) {
      setPdfStatus("idle");
      setNumPages(0);
      pdfDocRef.current = null;
      loadedUrlRef.current = "";
      return;
    }

    async function loadPdf() {
      try {
        if (loadedUrlRef.current !== basePdfPath) {
          setPdfStatus("loading");
          setPdfError("");
          const resp = await fetch(basePdfPath!);
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          const buf = await resp.arrayBuffer();
          if (cancelled) return;
          const task = pdfjsLib.getDocument({ data: new Uint8Array(buf), useSystemFonts: true, disableFontFace: false });
          const doc = await task.promise;
          if (cancelled) {
            doc.destroy();
            return;
          }
          if (pdfDocRef.current) {
            try { pdfDocRef.current.destroy(); } catch { /* ignore */ }
          }
          pdfDocRef.current = doc;
          loadedUrlRef.current = basePdfPath!;
          setNumPages(doc.numPages);
        }
        setPdfStatus("ready");
      } catch (err) {
        if (!cancelled) {
          setPdfStatus("error");
          setPdfError(err instanceof Error ? err.message : "Could not render PDF page.");
        }
      }
    }

    void loadPdf();
    return () => {
      cancelled = true;
    };
  }, [basePdfPath]);

  // Render active PDF page onto canvas + compute verified bounding-box overlay when present
  useEffect(() => {
    let cancelled = false;
    async function renderPage() {
      const doc = pdfDocRef.current;
      const canvas = canvasRef.current;
      if (!doc || !canvas || pdfStatus !== "ready") return;
      const pageNum = Math.max(1, Math.min(currentPage, doc.numPages));
      try {
        const page = await doc.getPage(pageNum);
        if (cancelled) return;
        const baseViewport = page.getViewport({ scale: 1 });
        const targetWidth = Math.max(300, widthPx - 56) * zoom;
        const scale = targetWidth / baseViewport.width;
        const viewport = page.getViewport({ scale });
        const dpr = Math.min(window.devicePixelRatio || 1, 2);

        canvas.width = Math.floor(viewport.width * dpr);
        canvas.height = Math.floor(viewport.height * dpr);
        canvas.style.width = `${Math.floor(viewport.width)}px`;
        canvas.style.height = `${Math.floor(viewport.height)}px`;

        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        await page.render({ canvasContext: ctx, viewport }).promise;

        // Apply verified PDF bounding-box highlight ONLY when exact coordinates match the cited page
        if (
          Array.isArray(src?.bbox) &&
          src.bbox.length === 4 &&
          src.page === pageNum &&
          src.page_width &&
          src.page_height
        ) {
          const [x0, y0, x1, y1] = src.bbox;
          const sx = viewport.width / src.page_width;
          const sy = viewport.height / src.page_height;
          setBboxOverlay({
            left: Math.max(0, x0 * sx - 3),
            top: Math.max(0, y0 * sy - 2),
            width: Math.max(18, (x1 - x0) * sx + 6),
            height: Math.max(14, (y1 - y0) * sy + 4),
          });
        } else {
          setBboxOverlay(null);
        }
      } catch {
        // ignore transient render interruption during rapid zoom/page switching
      }
    }
    void renderPage();
    return () => {
      cancelled = true;
    };
  }, [pdfStatus, currentPage, zoom, widthPx, src]);

  // Optional live SEC surrounding HTML context
  useEffect(() => {
    setSecBlocks(null);
    const issuerKey = src?.cik || src?.ticker || src?.company;
    if (!liveSecEnabled || !src?.accession || !issuerKey) return;
    let cancelled = false;
    Api.readEvidence({
      issuer: String(issuerKey),
      accession: String(src.accession),
      query: src.quoted_span || src.metric || src.section || "",
      max_blocks: 5,
      knowledge_as_of: cutoff || undefined,
    })
      .then((res) => { if (!cancelled) setSecBlocks(res.blocks || []); })
      .catch(() => { if (!cancelled) setSecBlocks([]); });
    return () => { cancelled = true; };
  }, [src?.id, liveSecEnabled, cutoff]);

  if (!src) return null;

  const startResize = (e: React.MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = widthPx;
    setResizing(true);
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    const maxW = Math.min(760, Math.max(440, Math.floor(window.innerWidth * 0.56)));
    const onMove = (ev: MouseEvent) => {
      setWidthPx(Math.max(360, Math.min(maxW, startW + (startX - ev.clientX))));
    };
    const onUp = () => {
      setResizing(false);
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const docTitle = [src.company || src.ticker || src.document || tr(lang, "evidenceTitle"), src.form, src.period].filter(Boolean).join(" · ");
  const cleanSection = src.section_path || (src.section && src.section !== "document" ? src.section : null);
  const subParts = [
    src.document && src.document !== src.company ? src.document : null,
    src.page != null ? `${lang === "vi" ? "Trang" : "Page"} ${src.page}` : null,
    cleanSection,
    src.filed ? `${lang === "vi" ? "Công bố" : "Filed"} ${src.filed}` : null,
  ].filter(Boolean);

  const rawVal = String(src.cell_text || src.value || "").trim();
  const formattedVal = /^-?\d+(\.\d+)?$/.test(rawVal) ? formatLocaleNumber(rawVal, lang) : rawVal;
  const hasDollar = formattedVal.includes("$");
  const unitPart = src.unit && !(hasDollar && src.unit === "USD") ? src.unit : null;
  const displayVal = [formattedVal, src.original_scale, unitPart].filter(Boolean).join(" ");

  return (
    <motion.aside
      id="evidence-panel"
      role="complementary"
      aria-label={tr(lang, "evidenceTitle")}
      initial={reduce ? { opacity: 0 } : { opacity: 0, x: 24 }}
      animate={{ opacity: 1, x: 0 }}
      exit={reduce ? { opacity: 0 } : { opacity: 0, x: 18, transition: { duration: 0.14 } }}
      transition={reduce ? { duration: 0.08 } : ARC_MOTION.spring.smooth}
      style={{ width: `${widthPx}px`, maxWidth: "56vw" }}
      className="relative shrink-0 h-full bg-[var(--bg-surface)] border-l border-[var(--border-strong)] flex flex-col z-30"
    >
      {/* Tactile Drag Resize Handle (double-click resets width) */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label={lang === "vi" ? "Kéo để thay đổi chiều rộng bảng bằng chứng (nhấp đúp để đặt lại)" : "Resize evidence panel (double-click to reset)"}
        title={lang === "vi" ? "Kéo để mở rộng / thu gọn (nhấp đúp đặt lại)" : "Drag to resize · double-click to reset"}
        onMouseDown={startResize}
        onDoubleClick={() => setWidthPx(480)}
        className={`group absolute -left-1.5 top-0 bottom-0 w-3 cursor-col-resize z-40 flex items-center justify-center transition-colors ${
          resizing ? "bg-[var(--brand-accent)]/25" : "hover:bg-[var(--brand-accent)]/18"
        }`}
      >
        <span
          aria-hidden="true"
          className={`w-1 h-12 rounded-full transition-colors ${
            resizing ? "bg-[var(--brand-accent)]" : "bg-[var(--border-strong)]/80 group-hover:bg-[var(--brand-accent)]"
          }`}
        />
      </div>

      {/* Panel Header */}
      <header className="px-4 py-3 border-b border-[var(--border-default)] flex items-start justify-between gap-3 shrink-0">
        <div className="min-w-0">
          <div className="text-sm font-semibold text-[var(--ink-primary)] truncate">{docTitle}</div>
          {subParts.length > 0 && (
            <div className="text-xs text-[var(--ink-muted)] mt-0.5 truncate">{subParts.join(" · ")}</div>
          )}
        </div>
        <Button variant="ghost" size="icon" aria-label={tr(lang, "close")} onClick={onClose}>
          <X className="w-4 h-4" />
        </Button>
      </header>

      {/* Toolbar (wraps cleanly down to 360px width so zero text or icon overlap) */}
      <div className="px-4 py-2 bg-[var(--bg-subtle)] border-b border-[var(--border-default)] flex items-center justify-between flex-wrap gap-2 text-xs shrink-0">
        <span className="font-mono-code text-[var(--ink-secondary)]">
          {activeIndex + 1} / {sources.length}
          {numPages > 0 ? ` · p.${currentPage}/${numPages}` : src.page != null ? ` · p.${src.page}` : ""}
        </span>
        <div className="flex items-center gap-1.5">
          {pdfStatus === "ready" && (
            <>
              <Button variant="ghost" size="sm" aria-label="Zoom out" onClick={() => setZoom((z) => Math.max(0.7, +(z - 0.15).toFixed(2)))}>
                <ZoomOut className="w-3.5 h-3.5" />
              </Button>
              <span className="font-mono-code text-[11px] w-10 text-center">{Math.round(zoom * 100)}%</span>
              <Button variant="ghost" size="sm" aria-label="Zoom in" onClick={() => setZoom((z) => Math.min(2.0, +(z + 0.15).toFixed(2)))}>
                <ZoomIn className="w-3.5 h-3.5" />
              </Button>
            </>
          )}
          <Button
            variant="secondary"
            size="sm"
            onClick={async () => {
              const cit = `[Source ${src.citation || activeIndex + 1}] ${docTitle} ${subParts.join(" · ")} ${src.quoted_span || src.excerpt || ""}`.trim();
              try {
                await navigator.clipboard.writeText(cit);
                onToast(tr(lang, "copiedToast"));
              } catch {
                onToast(cit.slice(0, 72));
              }
            }}
          >
            <Copy className="w-3.5 h-3.5" />
            {tr(lang, "copyCitation")}
          </Button>
          {rawPdfUrl && (
            <a
              href={rawPdfUrl}
              target="_blank"
              rel="noopener"
              className="inline-flex items-center gap-1.5 h-8 px-2.5 rounded-[6px] border border-[var(--border-strong)] bg-[var(--bg-surface)] text-xs font-medium text-[var(--ink-primary)] hover:bg-[var(--bg-hover)] no-underline"
            >
              <ExternalLink className="w-3.5 h-3.5" />
              {tr(lang, "openFullPdf")}
            </a>
          )}
        </div>
      </div>

      {/* Scrollable Evidence Body */}
      <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-4">
        {claimText && (
          <div className="flex gap-2.5 p-3 rounded-[8px] bg-[var(--brand-subtle)] border border-[var(--brand-subtle-border)] text-xs text-[var(--brand-subtle-ink)]">
            <ShieldCheck className="w-4 h-4 shrink-0 mt-0.5" />
            <div className="flex flex-col gap-1 min-w-0">
              <strong className="font-semibold">{lang === "vi" ? "Nhận định được hỗ trợ" : "Supported claim"}</strong>
              <span className="leading-relaxed">{claimText.replaceAll("**", "")}</span>
            </div>
          </div>
        )}

        {/* Structured Value Tile */}
        {(displayVal || src.row_label || src.table_title) && (
          <div className="p-3.5 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] flex flex-col gap-1">
            <span className="text-xs text-[var(--ink-muted)]">
              {[humanizeCode(src.metric || src.metric_id) || src.row_label, src.period, src.scope].filter(Boolean).join(" · ")}
            </span>
            {displayVal && (
              <strong className="text-xl font-bold tabular-nums text-[var(--ink-primary)]">{displayVal}</strong>
            )}
            {src.table_title && <span className="text-xs text-[var(--ink-secondary)]">{src.table_title}</span>}
            {src.column_header && (
              <span className="text-xs text-[var(--ink-muted)]">
                {lang === "vi" ? "Cột" : "Column"}: {src.column_header}
                {src.accounting_regime ? ` · ${src.accounting_regime}` : ""}
              </span>
            )}
          </div>
        )}

        {/* Vietnamese Verified Cell Crop PNG */}
        {cropUrl && (
          <div className="flex flex-col gap-1.5">
            <span className="text-xs font-semibold text-[var(--ink-secondary)]">{tr(lang, "croppedCellTitle")}</span>
            <div className="rounded-[8px] border border-[var(--border-strong)] bg-white p-2 overflow-hidden">
              <img src={cropUrl} alt={`${tr(lang, "croppedCellTitle")} p.${src.page || ""}`} className="w-full h-auto rounded" loading="lazy" />
            </div>
            {src.extraction_method && (
              <span className="text-[11px] font-mono-code text-[var(--ink-muted)]">
                {src.extraction_method}
                {Array.isArray(src.bbox) ? ` · bbox [${src.bbox.map((n) => Math.round(n)).join(", ")}]` : ""}
              </span>
            )}
          </div>
        )}

        {/* LIVE Mozilla PDF.js Canvas Page Viewer (works cleanly under CSP frame-ancestors 'none'!) */}
        {basePdfPath && (
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-[var(--ink-secondary)] inline-flex items-center gap-1.5">
                <FileText className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
                {tr(lang, "pdfPreviewTitle")}
              </span>
              {numPages > 1 && (
                <div className="flex items-center gap-1">
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={currentPage <= 1}
                    aria-label="Previous PDF page"
                    onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                  >
                    <ChevronLeft className="w-3.5 h-3.5" />
                  </Button>
                  <span className="text-[11px] font-mono-code px-1.5 text-[var(--ink-muted)]">
                    {currentPage} / {numPages}
                  </span>
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={currentPage >= numPages}
                    aria-label="Next PDF page"
                    onClick={() => setCurrentPage((p) => Math.min(numPages, p + 1))}
                  >
                    <ChevronRight className="w-3.5 h-3.5" />
                  </Button>
                </div>
              )}
            </div>

            <div className="relative overflow-auto max-h-[520px] rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-subtle)] p-2">
              {pdfStatus === "loading" && (
                <div className="h-56 flex items-center justify-center gap-2 text-xs text-[var(--ink-muted)]">
                  <Loader2 className="w-4 h-4 animate-spin text-[var(--brand-accent)]" />
                  <span>{lang === "vi" ? "Đang dựng trang PDF gốc…" : "Rendering original PDF page…"}</span>
                </div>
              )}
              {pdfStatus === "error" && (
                <div className="p-4 text-xs text-[var(--ink-muted)]">
                  {pdfError}
                </div>
              )}
              <div className="relative inline-block">
                <canvas ref={canvasRef} className={pdfStatus === "ready" ? "block rounded shadow-sm bg-white" : "hidden"} />
                {bboxOverlay && pdfStatus === "ready" && (
                  <div
                    aria-label="Verified evidence cell highlight"
                    style={{
                      left: `${bboxOverlay.left}px`,
                      top: `${bboxOverlay.top}px`,
                      width: `${bboxOverlay.width}px`,
                      height: `${bboxOverlay.height}px`,
                    }}
                    className="absolute pointer-events-none border-2 border-[var(--brand-accent)] bg-[var(--brand-accent)]/15 rounded-[2px]"
                  />
                )}
              </div>
            </div>
          </div>
        )}

        {/* Quoted Span / Excerpt */}
        {(src.excerpt || src.quoted_span) && (
          <div className="flex flex-col gap-1.5">
            <span className="text-xs font-semibold text-[var(--ink-secondary)]">{tr(lang, "citedPassage")}</span>
            <HighlightedExcerpt text={src.excerpt || src.quoted_span || ""} needle={src.cell_text || src.value || src.quoted_span} />
          </div>
        )}

        {/* Official Links & Provenance Hash */}
        {(officialUrl || factsUrl) && (
          <div className="flex flex-wrap gap-2">
            {officialUrl && (
              <a
                href={officialUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 h-8 px-3 rounded-[6px] border border-[var(--border-strong)] bg-[var(--bg-surface)] text-xs font-medium text-[var(--ink-primary)] hover:bg-[var(--bg-hover)] no-underline"
              >
                <ExternalLink className="w-3.5 h-3.5" />
                {tr(lang, "openOfficialFiling")}
              </a>
            )}
            {factsUrl && (
              <a
                href={factsUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 h-8 px-3 rounded-[6px] border border-[var(--border-strong)] bg-[var(--bg-surface)] text-xs font-medium text-[var(--ink-primary)] hover:bg-[var(--bg-hover)] no-underline"
              >
                <ExternalLink className="w-3.5 h-3.5" />
                {tr(lang, "openSecFacts")}
              </a>
            )}
          </div>
        )}

        {(src.accession || src.content_sha256 || src.tag) && (
          <div className="p-3 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] font-mono-code text-[11.5px] text-[var(--ink-secondary)] space-y-1">
            {src.accession && <div>Accession: {src.accession}</div>}
            {src.tag && <div>XBRL Tag: {src.tag}</div>}
            {src.revision && <div>Basis: {humanizeCode(src.revision)}</div>}
            {src.content_sha256 && <div>SHA-256: {String(src.content_sha256).slice(0, 28)}…</div>}
          </div>
        )}

        {secBlocks && secBlocks.length > 0 && (
          <div className="flex flex-col gap-2">
            <span className="text-xs font-semibold text-[var(--ink-secondary)]">
              {lang === "vi" ? "Ngữ cảnh HTML từ hồ sơ SEC" : "Surrounding SEC Filing Context"}
            </span>
            {secBlocks.map((blk, idx) => (
              <div key={idx} className="p-3 rounded-[8px] border border-[var(--border-default)] space-y-1.5">
                {blk.section_heading && <div className="text-xs font-semibold text-[var(--ink-primary)]">{blk.section_heading}</div>}
                <HighlightedExcerpt text={blk.text || blk.excerpt || ""} needle={src.quoted_span} />
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Footer Prev/Next Source */}
      <footer className="px-4 py-2.5 border-t border-[var(--border-default)] bg-[var(--bg-subtle)] flex items-center justify-between gap-2">
        <Button variant="secondary" size="sm" disabled={activeIndex <= 0} onClick={() => onChangeIndex(Math.max(0, activeIndex - 1))}>
          <ChevronLeft className="w-3.5 h-3.5" />
          {tr(lang, "prevSource")}
        </Button>
        <Badge tone="neutral">{activeIndex + 1} / {sources.length}</Badge>
        <Button variant="secondary" size="sm" disabled={activeIndex >= sources.length - 1} onClick={() => onChangeIndex(Math.min(sources.length - 1, activeIndex + 1))}>
          {tr(lang, "nextSource")}
          <ChevronRight className="w-3.5 h-3.5" />
        </Button>
      </footer>
    </motion.aside>
  );
}
