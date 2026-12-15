"""Generate minimalist, GitHub light/dark compatible technical architecture SVGs for FiSco.

Run:
    python docs/assets/render_architecture.py

Produces (all vector SVGs, zero external dependencies):
    - docs/assets/fisco-system-architecture-light.svg
    - docs/assets/fisco-system-architecture-dark.svg
    - docs/assets/fisco-runtime-verification-light.svg
    - docs/assets/fisco-runtime-verification-dark.svg
    - docs/assets/fisco-storage-migration-light.svg
    - docs/assets/fisco-storage-migration-dark.svg
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

ASSETS_DIR = Path(__file__).resolve().parent

FONT_SANS = "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
FONT_MONO = "ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, monospace"


@dataclass(frozen=True)
class Theme:
    name: str
    bg: str
    zone_bg: str
    zone_bg_alt: str
    zone_stroke: str
    node_bg: str
    node_bg_emph: str
    node_stroke: str
    node_stroke_muted: str
    text_primary: str
    text_secondary: str
    text_muted: str
    badge_bg: str
    badge_stroke: str
    badge_text: str
    edge_primary: str
    edge_secondary: str
    divider: str


LIGHT = Theme(
    name="light",
    bg="#FFFFFF",
    zone_bg="#F8FAFC",
    zone_bg_alt="#F1F5F9",
    zone_stroke="#CBD5E1",
    node_bg="#FFFFFF",
    node_bg_emph="#F1F5F9",
    node_stroke="#334155",
    node_stroke_muted="#64748B",
    text_primary="#0F172A",
    text_secondary="#334155",
    text_muted="#64748B",
    badge_bg="#F1F5F9",
    badge_stroke="#94A3B8",
    badge_text="#334155",
    edge_primary="#1E293B",
    edge_secondary="#64748B",
    divider="#E2E8F0",
)

DARK = Theme(
    name="dark",
    bg="#0D1117",
    zone_bg="#161B22",
    zone_bg_alt="#1C2128",
    zone_stroke="#30363D",
    node_bg="#0D1117",
    node_bg_emph="#1C2128",
    node_stroke="#8B949E",
    node_stroke_muted="#6E7681",
    text_primary="#F0F6FC",
    text_secondary="#C9D1D9",
    text_muted="#8B949E",
    badge_bg="#21262D",
    badge_stroke="#484F58",
    badge_text="#C9D1D9",
    edge_primary="#C9D1D9",
    edge_secondary="#8B949E",
    divider="#21262D",
)


class SvgCanvas:
    def __init__(self, width: int, height: int, theme: Theme, title: str, subtitle: str) -> None:
        self.width = width
        self.height = height
        self.t = theme
        self.title = title
        self.subtitle = subtitle
        self.parts: list[str] = []

    def _add(self, s: str) -> None:
        self.parts.append(s)

    def header(self) -> None:
        t = self.t
        self._add(
            f'<rect x="0" y="0" width="{self.width}" height="{self.height}" fill="{t.bg}" rx="6"/>'
        )
        self._add(
            f'<text x="28" y="34" font-family="{FONT_SANS}" font-size="16" font-weight="700" '
            f'fill="{t.text_primary}" letter-spacing="-0.2">{escape(self.title)}</text>'
        )
        self._add(
            f'<text x="28" y="54" font-family="{FONT_SANS}" font-size="11.5" font-weight="400" '
            f'fill="{t.text_muted}">{escape(self.subtitle)}</text>'
        )
        self._add(
            f'<line x1="28" y1="68" x2="{self.width - 28}" y2="68" stroke="{t.divider}" stroke-width="1"/>'
        )

    def zone(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        label: str,
        *,
        tag: str | None = None,
        style: str = "solid",
        alt: bool = False,
    ) -> None:
        t = self.t
        bg = t.zone_bg_alt if alt else t.zone_bg
        dash = ' stroke-dasharray="6,4"' if style == "dashed" else (' stroke-dasharray="2,3"' if style == "dotted" else "")
        self._add(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="4" '
            f'fill="{bg}" stroke="{t.zone_stroke}" stroke-width="1"{dash}/>'
        )
        self._add(
            f'<text x="{x + 12}" y="{y + 18}" font-family="{FONT_SANS}" font-size="10.2" '
            f'font-weight="700" letter-spacing="0.55" fill="{t.text_secondary}">{escape(label.upper())}</text>'
        )
        if tag:
            tw = max(56, int(len(tag) * 5.8) + 14)
            tx = x + w - tw - 10
            self._add(
                f'<rect x="{tx}" y="{y + 6}" width="{tw}" height="17" rx="3" '
                f'fill="{t.badge_bg}" stroke="{t.badge_stroke}" stroke-width="0.8"/>'
            )
            self._add(
                f'<text x="{tx + tw / 2:.1f}" y="{y + 17.5}" text-anchor="middle" '
                f'font-family="{FONT_MONO}" font-size="8.8" font-weight="500" fill="{t.badge_text}">{escape(tag)}</text>'
            )

    def node(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        title: str,
        lines: list[str],
        *,
        status: str | None = None,
        style: str = "solid",
        emph: bool = False,
    ) -> None:
        t = self.t
        fill = t.node_bg_emph if emph else t.node_bg
        stroke = t.node_stroke if style == "solid" else t.node_stroke_muted
        sw = "1.3" if emph else "1.05"
        dash = ""
        if style == "dashed":
            dash = ' stroke-dasharray="5,3"'
        elif style == "dotted":
            dash = ' stroke-dasharray="2,2.5"'
        self._add(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3.5" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{dash}/>'
        )
        title_y = y + 19
        self._add(
            f'<text x="{x + 10}" y="{title_y}" font-family="{FONT_SANS}" font-size="11.3" '
            f'font-weight="650" fill="{t.text_primary}">{escape(title)}</text>'
        )
        if status:
            bw = max(46, int(len(status) * 5.6) + 12)
            bx = x + w - bw - 8
            self._add(
                f'<rect x="{bx:.1f}" y="{y + 7}" width="{bw:.1f}" height="15" rx="2.5" '
                f'fill="{t.badge_bg}" stroke="{t.badge_stroke}" stroke-width="0.75"/>'
            )
            self._add(
                f'<text x="{bx + bw / 2:.1f}" y="{y + 17.3}" text-anchor="middle" '
                f'font-family="{FONT_MONO}" font-size="8.3" fill="{t.badge_text}">{escape(status)}</text>'
            )
        cy = title_y + 15
        for line in lines:
            is_mono = line.startswith("@")
            txt = line[1:] if is_mono else line
            font = FONT_MONO if is_mono else FONT_SANS
            size = "9.1" if is_mono else "9.8"
            color = t.text_muted if is_mono else t.text_secondary
            self._add(
                f'<text x="{x + 10}" y="{cy}" font-family="{font}" font-size="{size}" '
                f'fill="{color}">{escape(txt)}</text>'
            )
            cy += 13.5

    def edge(
        self,
        points: list[tuple[int, int]],
        *,
        label: str | None = None,
        label_pos: tuple[int, int] | None = None,
        dashed: bool = False,
        muted: bool = False,
        both_ends: bool = False,
        arrow: bool = True,
    ) -> None:
        t = self.t
        color = t.edge_secondary if muted else t.edge_primary
        dash = ' stroke-dasharray="4,3"' if dashed else ""
        pts = " ".join(f"{px},{py}" for px, py in points)
        m_end = ""
        if arrow:
            m_end = ' marker-end="url(#arrow-muted)"' if muted else ' marker-end="url(#arrow)"'
        m_start = ""
        if both_ends:
            m_start = ' marker-start="url(#arrow-start-muted)"' if muted else ' marker-start="url(#arrow-start)"'
        self._add(
            f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.15" '
            f'stroke-linejoin="miter"{dash}{m_start}{m_end}/>'
        )
        if label:
            if label_pos is None:
                mid = len(points) // 2
                lx = (points[mid - 1][0] + points[mid][0]) // 2
                ly = (points[mid - 1][1] + points[mid][1]) // 2
            else:
                lx, ly = label_pos
            lw = len(label) * 5.4 + 10
            self._add(
                f'<rect x="{lx - lw / 2:.1f}" y="{ly - 8.5}" width="{lw:.1f}" height="14.5" rx="2" '
                f'fill="{t.bg}" stroke="{t.divider}" stroke-width="0.65"/>'
            )
            self._add(
                f'<text x="{lx}" y="{ly + 2}" text-anchor="middle" font-family="{FONT_MONO}" '
                f'font-size="8.5" fill="{t.text_secondary}">{escape(label)}</text>'
            )

    def legend(self, y: int) -> None:
        t = self.t
        self._add(
            f'<line x1="28" y1="{y}" x2="{self.width - 28}" y2="{y}" stroke="{t.divider}" stroke-width="1"/>'
        )
        ly = y + 19
        items = [
            ("solid_box", "Implemented (default / active)"),
            ("dashed_box", "Opt-in / Active PostgreSQL migration"),
            ("dotted_box", "Conditional / Optional / Legacy"),
            ("solid_line", "Runtime control & data flow"),
            ("dashed_line", "Conditional fallback / DB write / backfill"),
        ]
        cx = 28
        for kind, text in items:
            if kind == "solid_box":
                self._add(
                    f'<rect x="{cx}" y="{ly - 9}" width="18" height="11" rx="2" fill="{t.node_bg}" '
                    f'stroke="{t.node_stroke}" stroke-width="1.1"/>'
                )
            elif kind == "dashed_box":
                self._add(
                    f'<rect x="{cx}" y="{ly - 9}" width="18" height="11" rx="2" fill="{t.node_bg}" '
                    f'stroke="{t.node_stroke_muted}" stroke-width="1.1" stroke-dasharray="4,2"/>'
                )
            elif kind == "dotted_box":
                self._add(
                    f'<rect x="{cx}" y="{ly - 9}" width="18" height="11" rx="2" fill="{t.node_bg}" '
                    f'stroke="{t.node_stroke_muted}" stroke-width="1.1" stroke-dasharray="1.8,2"/>'
                )
            elif kind == "solid_line":
                self._add(
                    f'<line x1="{cx}" y1="{ly - 3}" x2="{cx + 22}" y2="{ly - 3}" '
                    f'stroke="{t.edge_primary}" stroke-width="1.2" marker-end="url(#arrow)"/>'
                )
            elif kind == "dashed_line":
                self._add(
                    f'<line x1="{cx}" y1="{ly - 3}" x2="{cx + 22}" y2="{ly - 3}" '
                    f'stroke="{t.edge_secondary}" stroke-width="1.2" stroke-dasharray="4,3" marker-end="url(#arrow-muted)"/>'
                )
            self._add(
                f'<text x="{cx + 28}" y="{ly}" font-family="{FONT_SANS}" font-size="10" '
                f'fill="{t.text_muted}">{escape(text)}</text>'
            )
            cx += 38 + int(len(text) * 5.65) + 18

    def render(self) -> str:
        t = self.t
        defs = f"""  <defs>
    <marker id="arrow" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 1 1.5 L 9 5 L 1 8.5 z" fill="{t.edge_primary}"/>
    </marker>
    <marker id="arrow-muted" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 1 1.5 L 9 5 L 1 8.5 z" fill="{t.edge_secondary}"/>
    </marker>
    <marker id="arrow-start" viewBox="0 0 10 10" refX="1.5" refY="5" markerWidth="6" markerHeight="6" orient="auto">
      <path d="M 9 1.5 L 1 5 L 9 8.5 z" fill="{t.edge_primary}"/>
    </marker>
    <marker id="arrow-start-muted" viewBox="0 0 10 10" refX="1.5" refY="5" markerWidth="6" markerHeight="6" orient="auto">
      <path d="M 9 1.5 L 1 5 L 9 8.5 z" fill="{t.edge_secondary}"/>
    </marker>
  </defs>"""
        body = "\n  ".join(self.parts)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" '
            f'viewBox="0 0 {self.width} {self.height}" role="img" aria-label="{escape(self.title)}">\n'
            f"{defs}\n  {body}\n</svg>\n"
        )


# ---------------------------------------------------------------------------
# Diagram 1: Main Overall System Architecture (Flow-first, 5 clean layers)
# ---------------------------------------------------------------------------


def build_system_architecture(theme: Theme) -> str:
    c = SvgCanvas(
        1260,
        990,
        theme,
        "FiSco — System Architecture",
        "End-to-end request, agentic RAG orchestration, ingestion, verification, and PostgreSQL 17 + pgvector data flow",
    )
    c.header()

    # 1. CLIENT LAYER (top center, y=84..166)
    c.zone(320, 84, 520, 82, "Client Layer")
    c.node(340, 112, 224, 42, "Web Application", ["@Research UI · PDF Viewer · Upload"])
    c.node(596, 112, 224, 42, "MCP Client & Exports", ["@stdio MCP (10 tools) · Excel .xlsx"])

    # 2. APPLICATION LAYER (left, x=44..288, y=198..768)
    c.zone(44, 198, 244, 570, "Application Layer", tag="API · Auth")
    c.node(62, 232, 208, 54, "API Server", [
        "@Starlette ASGI / HTTP Server",
        "Request validation & routing",
    ])
    c.node(62, 314, 208, 54, "OIDC / RBAC", [
        "@Authlib · Session & Scope",
        "Workspace access enforcement",
    ])
    c.node(62, 686, 208, 58, "Streaming Response", [
        "@NDJSON Stage Events",
        "Verified answer + PDF citations",
    ], emph=True)
    c.edge([(166, 286), (166, 314)])

    # 3. AI ENGINE (center, x=320..840, y=198..768)
    c.zone(320, 198, 520, 570, "AI Engine", tag="LangGraph · Deterministic + Conditional LLM")
    c.node(436, 226, 288, 46, "Query Planning", [
        "@Question Plan · knowledge_as_of cutoff",
    ])
    c.node(436, 290, 288, 46, "LangGraph Orchestration", [
        "@SpecialistResearchGraph · parallel fan-out",
    ])
    c.node(436, 354, 288, 46, "Complexity Router", [
        "@FAST | RESEARCH | UNSUPPORTED + RouteBudget",
    ], emph=True)

    # Split inside AI Engine
    c.node(338, 428, 214, 52, "Structured Lookup", [
        "@Cell Index · SEC XBRL · VN VAS",
    ])
    c.node(592, 428, 230, 52, "Hybrid Retrieval", [
        "@pgvector HNSW · GIN FTS · RRF",
    ])
    c.node(592, 502, 230, 48, "Cross-Encoder Reranking", [
        "@MiniLM (conditional) + follow-up",
    ], style="dotted")

    # Converged computation, fallback, verification
    c.node(426, 568, 268, 46, "Financial Computation", [
        "@Deterministic Python Decimal DAG",
    ], emph=True)
    c.node(426, 632, 268, 46, "Conditional LLM Fallback", [
        "@Groq gpt-oss-120b (budget-capped)",
    ], style="dotted")
    c.node(404, 698, 312, 52, "Evidence & Claim Verification", [
        "@EvidenceLedger · Fail-Closed Release Gate",
    ], emph=True)

    # AI Engine internal arrows
    c.edge([(580, 272), (580, 290)])
    c.edge([(580, 336), (580, 354)])
    # Router -> Lookup (left) & Hybrid Retrieval (right)
    c.edge([(510, 400), (510, 414), (445, 414), (445, 428)], label="direct", label_pos=(466, 414))
    c.edge([(650, 400), (650, 414), (707, 414), (707, 428)], label="research", label_pos=(690, 414))
    # Hybrid Retrieval -> Reranking + bounded RETRIEVE_MORE loop
    c.edge([(707, 480), (707, 502)], dashed=True, muted=True)
    c.edge([(822, 526), (832, 526), (832, 454), (822, 454)], dashed=True, muted=True)
    # Lookup & Reranking -> Financial Computation
    c.edge([(445, 480), (445, 556), (510, 556), (510, 568)])
    c.edge([(707, 550), (707, 558), (610, 558), (610, 568)])
    # Computation -> Verification (direct left bypass) & Conditional LLM Fallback (center dotted)
    c.edge([(560, 614), (560, 632)], dashed=True, muted=True)
    c.edge([(560, 678), (560, 698)], dashed=True, muted=True)
    c.edge([(426, 591), (392, 591), (392, 724), (404, 724)], label="direct math", label_pos=(392, 656))

    # 4. INGESTION LAYER (right, x=872..1232, y=198..768)
    c.zone(872, 198, 360, 570, "Ingestion Layer", tag="Offline & Async")
    c.node(890, 236, 154, 50, "SEC EDGAR", ["@10-K · 10-Q · 8-K"])
    c.node(1060, 236, 154, 50, "Vietnamese Reports", ["@HOSE · VAS PDFs"])
    c.node(934, 326, 236, 50, "Background Worker", ["@Async EDGAR & Filing Jobs"])
    c.node(916, 416, 272, 52, "OCR / iXBRL / PDF Parsing", ["@PaddleOCR · Arelle · pypdf tables"])
    c.node(916, 510, 272, 52, "Chunking & Embedding", ["@Structure-aware · Nomic v1.5 (768-d)"])

    # Ingestion internal arrows
    c.edge([(967, 286), (967, 306), (1052, 306), (1052, 326)])
    c.edge([(1137, 286), (1137, 306), (1052, 306)], arrow=False)
    c.edge([(1052, 376), (1052, 416)])
    c.edge([(1052, 468), (1052, 510)])

    # 5. DATA LAYER (bottom right/center, x=320..1232, y=800..944)
    c.zone(320, 800, 912, 144, "Data Layer")
    # PostgreSQL 17 unified box
    c.zone(338, 826, 578, 104, "PostgreSQL 17 (pgvector)", tag="Unified Store", alt=True)
    c.node(354, 856, 172, 58, "pgvector HNSW", ["@768-d dense cosine"])
    c.node(540, 856, 172, 58, "Full-Text Search", ["@tsvector GIN index"])
    c.node(726, 856, 174, 58, "Metadata & Ledgers", ["@Filings · Cutoffs · Jobs"])
    # PDF Storage box
    c.node(934, 826, 280, 104, "PDF Storage", [
        "@Immutable SEC & VN PDFs",
        "SHA-256 pinned on disk / volume",
        "Direct page & bbox reopening",
        "(Never stored as DB BLOBs)",
    ], emph=True)

    # 6. EVALUATION & CI BOUNDARY (bottom left, x=44..288, y=800..944, isolated!)
    c.zone(44, 800, 244, 144, "Evaluation & CI", tag="Isolated", style="dashed", alt=True)
    c.node(60, 830, 212, 46, "Frozen Benchmarks", ["@FinanceBench V2 · M6 · VN80"])
    c.node(60, 886, 212, 46, "GitHub Actions CI", ["@195 suites · PG17 · OCR · XLSX"])

    # --- CLEAN INTER-LAYER CONNECTORS (zero text collisions!) ---
    # Client -> Application Layer (Web App -> API Server)
    c.edge([(452, 154), (452, 180), (166, 180), (166, 232)], label="HTTP request", label_pos=(258, 180))
    # Client -> AI Engine (MCP Client -> Query Planning, entering left of zone tag at x=530)
    c.edge([(708, 154), (708, 180), (530, 180), (530, 226)], label="MCP tool call", label_pos=(630, 180))
    # Application Layer -> AI Engine (OIDC/RBAC -> Query Planning)
    c.edge([(270, 341), (304, 341), (304, 249), (436, 249)], label="authorized", label_pos=(358, 249))
    # AI Engine -> Application Layer (Verification -> Streaming Response)
    c.edge([(404, 724), (270, 724)])
    # Application Layer -> Client Layer (Streaming Response -> Web Application along clean far-left rail x=20)
    c.edge([(62, 715), (20, 715), (20, 133), (340, 133)], label="stream answer", label_pos=(150, 133))

    # AI Engine -> Data Layer (read/verify paths cleanly routed in y=774..794 corridor)
    # Structured Lookup -> Metadata & Ledgers (clean drop along left edge x=344)
    c.edge([(344, 480), (344, 784), (788, 784), (788, 856)], label="structured read", label_pos=(560, 784), dashed=True, muted=True)
    # Hybrid Retrieval -> pgvector HNSW & GIN FTS (drops cleanly at x=504 & x=626 avoiding PostgreSQL label)
    c.edge([(765, 480), (765, 492), (856, 492), (856, 773), (504, 773), (504, 856)], label="vector + FTS", label_pos=(690, 773), dashed=True, muted=True)
    c.edge([(626, 773), (626, 856)], dashed=True, muted=True)
    # Verification -> PDF Storage (reopen spans)
    c.edge([(716, 724), (848, 724), (848, 792), (1024, 792), (1024, 826)], label="verify PDF spans", label_pos=(938, 792), dashed=True, muted=True)

    # Ingestion Layer -> Data Layer (write/index paths)
    c.edge([(1188, 442), (1214, 442), (1214, 792), (1126, 792), (1126, 826)], label="store PDF", label_pos=(1170, 792), dashed=True, muted=True)
    c.edge([(1052, 562), (1052, 756), (866, 756), (866, 826)], label="index chunks & vectors", label_pos=(965, 756), dashed=True, muted=True)

    c.legend(958)
    return c.render()


# ---------------------------------------------------------------------------
# Diagram 2: Runtime Agent Orchestration, Fallback & Verification Flow
# ---------------------------------------------------------------------------


def build_runtime_verification(theme: Theme) -> str:
    c = SvgCanvas(
        1320,
        780,
        theme,
        "FiSco — Runtime Execution, Conditional Fallback & Verification Flow",
        "Request lifecycle inside answer_question() and SpecialistResearchGraph with budget caps, bounded follow-up retrieval, and fail-closed release",
    )
    c.header()

    # Stage 1: Planning & Routing (y=86..218)
    c.zone(28, 86, 1264, 132, "Stage 1 — Question Compilation, Scope Authorization & Complexity Routing")
    c.node(46, 118, 260, 86, "1. Input & Temporal Scope", [
        "@src/runtime/application.py",
        "Normalize VI/EN dates",
        "Bind knowledge_as_of cutoff",
        "Resolve authorized FilingScope",
    ])
    c.node(340, 118, 276, 86, "2. FinancialQuestionPlan", [
        "@compile_financial_question_plan()",
        "Extract entities, metrics, periods",
        "Compile formula & operand DAG",
        "Check CorpusMap availability",
    ])
    c.node(650, 118, 276, 86, "3. ComplexityRouter", [
        "Select route & RouteBudget:",
        "• FAST (4 nodes, direct lookup)",
        "• RESEARCH (8 nodes + fan-out)",
        "• UNSUPPORTED (0 downstream)",
    ], emph=True)
    c.node(988, 118, 286, 86, "4. Fast-Fail Gate", [
        "If UNSUPPORTED or cutoff gap:",
        "Stop immediately (0 tool/LLM calls)",
        "Emit explicit missing-evidence reason",
        "Zero speculative generation",
    ], style="dotted")
    c.edge([(306, 161), (340, 161)])
    c.edge([(616, 161), (650, 161)])
    c.edge([(926, 161), (988, 161)], label="stop", label_pos=(957, 148), dashed=True, muted=True)

    # Stage 2: Evidence Gathering & Computation (y=248..480)
    c.zone(28, 248, 1264, 232, "Stage 2 — Evidence Acquisition, Coverage Analysis & Deterministic Calculation")
    c.node(46, 280, 276, 88, "Direct Financial Lookup", [
        "@FinancialCellIndex · statement_columns",
        "SEC XBRL (CompanyFactsReplay)",
        "VietnamVasProvider (VAS tables)",
        "Resolves ~87% SEC / 100% VN locally",
    ], emph=True)
    c.node(356, 280, 290, 88, "Scoped Hybrid Retrieval", [
        "@PostgresHybridRetriever or .npz + FTS5",
        "Parallel Send fan-out per task",
        "Request-scoped retrieval_cache",
        "Conditional MiniLM cross-encoder",
    ])
    c.node(680, 280, 266, 88, "EvidenceDecisionLayer", [
        "@src/decision/policy.py",
        "Checks operand coverage, unit/scale,",
        "period alignment & source conflicts",
        "Outputs: ANSWER | RETRIEVE | ABSTAIN",
    ], emph=True)
    c.node(1012, 280, 262, 88, "Deterministic Engine", [
        "@FinancialOperationEngine",
        "Exact Python Decimal math",
        "Builds DERIVED_FACT lineage",
        "DeterministicWriter draft",
    ], emph=True)

    c.node(356, 392, 290, 74, "Bounded Follow-up Controller", [
        "@src/agent/adaptive_retrieval.py",
        "Targeted query on missing slot; dedup by",
        "query fingerprint; bounded rounds & tokens",
    ], status="BOUNDED", style="dashed")
    c.node(680, 392, 466, 74, "Conditional Evidence-Gated LLM Reader (Groq)", [
        "@evidence_gated_llm_reader.py · OptionalProviderWriter (gpt-oss-120b)",
        "Triggered ONLY on unresolved narrative/extraction gaps under hard",
        "LLMBudgetTracker caps; cached on disk; still verified in Stage 3",
    ], status="CONDITIONAL", style="dotted")

    # Stage 1 -> Stage 2
    c.edge([(740, 204), (740, 228), (184, 228), (184, 280)], label="FAST / direct", label_pos=(300, 228))
    c.edge([(815, 204), (815, 236), (501, 236), (501, 280)], label="RESEARCH", label_pos=(630, 236))
    # Stage 2 internal
    c.edge([(322, 324), (356, 324)], dashed=True, muted=True)
    c.edge([(646, 324), (680, 324)])
    c.edge([(946, 324), (1012, 324)], label="ANSWER", label_pos=(979, 310))
    c.edge([(768, 368), (768, 380), (646, 380), (646, 429)], label="RETRIEVE_MORE", label_pos=(707, 380), dashed=True, muted=True)
    c.edge([(356, 429), (338, 429), (338, 344), (356, 344)], dashed=True, muted=True)
    c.edge([(846, 368), (846, 392)], label="unresolved", label_pos=(892, 380), dashed=True, muted=True)

    # Stage 3: Evidence Ledger & Fail-Closed Release (y=512..714)
    c.zone(28, 512, 1264, 202, "Stage 3 — Evidence Ledger, Claim Verification & Fail-Closed Release Gate")
    c.node(46, 546, 276, 150, "Shared EvidenceLedger", [
        "@src/ledger/evidence_ledger.py",
        "Immutable snapshots per request:",
        "• EvidenceRecord (PDF page/span)",
        "• ObservedFact & DerivedCalculation",
        "• GeneratedClaim -> [Source N]",
        "• Source text kept out of public state",
        "Validates reference graph on merge",
    ], emph=True)
    c.node(356, 546, 290, 150, "Atomic & Claim-Level Verifier", [
        "@AtomicClaimVerifier · ClaimLevelVerifier",
        "Inspects ONLY cited chunks per claim",
        "Checks canonical [Source N] validity,",
        "entity/metric/period match, unit/scale,",
        "and recomputes ratios/growth in Decimal",
        "CandidateEvidenceGate & arbitration",
        "between deterministic & LLM drafts",
    ], emph=True)
    c.node(680, 546, 276, 150, "Single Bounded Correction Pass", [
        "@verify_and_release()",
        "If actionable arithmetic/sign mismatch",
        "on a uniquely bound operand (<= 1 pass),",
        "applies deterministic correction and",
        "re-runs full claim verification.",
        "Both initial and corrected passes are",
        "recorded in the request ledger.",
    ], status="MAX 1 PASS", style="dashed")
    c.node(990, 546, 284, 150, "Release Policy Output", [
        "Final disposition emitted to client:",
        "• VERIFIED: all claims & slots supported",
        "• PARTIAL: partial supported disclosure",
        "• ABSTAIN: missing operand / cutoff trap",
        "• REJECTED: contradiction / bad citation",
        "Returns answer + clickable PDF page/span",
        "+ calculation DAG & usage/cost receipt",
    ], emph=True)

    # Stage 2 -> Stage 3 (clean open drop channel at x=1210, zero box crossing!)
    c.edge([(1210, 368), (1210, 496), (184, 496), (184, 546)], label="facts & draft", label_pos=(560, 496))
    c.edge([(913, 466), (913, 496)], dashed=True, muted=True, arrow=False)
    # Stage 3 internal
    c.edge([(322, 621), (356, 621)])
    c.edge([(646, 621), (680, 621)])
    c.edge([(956, 621), (990, 621)])

    c.legend(734)
    return c.render()


# ---------------------------------------------------------------------------
# Diagram 3: Data Ingestion & PostgreSQL 17 Migration Topology
# ---------------------------------------------------------------------------


def build_storage_migration(theme: Theme) -> str:
    c = SvgCanvas(
        1300,
        720,
        theme,
        "FiSco — Data Ingestion, Indexing & PostgreSQL 17 Migration Topology",
        "Dual-backend architecture preserving local zero-setup execution alongside opt-in PostgreSQL 17 + pgvector HNSW + GIN FTS",
    )
    c.header()

    # Left: Ingestion Sources (x=28..388)
    c.zone(28, 86, 360, 570, "Ingestion & Extraction Pipelines")
    c.node(46, 120, 324, 112, "U.S. SEC Filings (10-K / 10-Q / 8-K)", [
        "@src/ingestion/sec_client.py (EDGAR API)",
        "inline_xbrl.py (Arelle optional extra)",
        "pdf_layout_tables.py (pypdf, pypdfium2)",
        "Preserves 0/1-based physical page & char spans",
        "SHA-256 content hashes pinned per document",
    ])
    c.node(46, 252, 324, 112, "Vietnam VAS Filings (HOSE / Scanned PDFs)", [
        "@vn_hose_client.py · vn_pdf_store.py",
        "vn_ocr_paddle.py (PaddleOCR optional extra)",
        "vn_table_extractor.py (TT200 / TT49 / TT210)",
        "Captures table cell bbox coordinates & line codes",
        "Enforces published_on / disclosure cutoffs",
    ])
    c.node(46, 384, 324, 112, "Chunking & Embedding Pipeline", [
        "@chunker.py · structured_pdf_chunks.py",
        "Embedder (nomic-embed-text-v1.5, 768-d CPU)",
        "Pinned model rev e9b6763023c676ca...",
        "Emits corpus_chunks.jsonl + embedded_chunks.jsonl",
        "Reads stay immutable and label-free",
    ])
    c.node(46, 516, 324, 120, "Idempotent Backfill & Parity CLI", [
        "@scripts/backfill_postgres_metadata.py",
        "--include-embeddings --verify-idempotency",
        "Double-run count check + 10-citation provenance",
        "parity + dense top-K overlap (>= 0.95) +",
        "rollback verification back to local",
    ], status="VERIFIED", style="dashed")
    c.edge([(208, 232), (208, 252)], muted=True)
    c.edge([(208, 364), (208, 384)])
    c.edge([(208, 496), (208, 516)], dashed=True, muted=True)

    # Middle: Reversible Backend Switch & Read/Write Plane (x=436..836)
    c.zone(436, 86, 400, 570, "Storage & Retrieval Abstraction Layer", tag="Reversible Switch")
    c.node(454, 120, 364, 98, "Configuration Switch", [
        "@configs/settings.py",
        "METADATA_BACKEND = local | postgres (default: local)",
        "RETRIEVAL_BACKEND = local | postgres (default: local)",
        "Local files are never modified or deleted on switch",
    ], emph=True)
    c.node(454, 242, 364, 124, "Local Backend (Default / Zero-Setup)", [
        "@LocalMetadataStore · FrozenDenseRetriever",
        "SparseFts5Index (SQLite FTS5 BM25 sidecar)",
        "FrozenPdfPages + .local/vn-pilot cache",
        "QdrantVectorStore (legacy / standalone)",
        "Used by offline CI, frozen eval & default local demo",
    ], status="DEFAULT")
    c.node(454, 390, 364, 134, "PostgreSQL Backend", [
        "@src/storage/metadata_store.py · postgres_retriever.py",
        "PostgresMetadataStore (psycopg 3)",
        "PostgresHybridRetriever (dense | fts | hybrid)",
        "SQL pushdown: document_ids, market, cutoff, scope",
        "RRF (k=60) fusing pgvector <=> + ts_rank_cd",
        "Portable embedding_json fallback without pgvector",
    ], status="OPT-IN", style="dashed", emph=True)
    c.node(454, 548, 364, 88, "Runtime HTTP & Sync Integration", [
        "@scripts/run_local_research.py",
        "GET /api/workspace · GET /api/metadata/filings",
        "GET /api/metadata/citation · POST /api/metadata/search",
        "VN PDF upload auto-upserts metadata when PG attached",
    ], style="dashed")

    # Right: Physical Stores (x=888..1272)
    c.zone(888, 86, 384, 570, "Physical Persistence & Migration State")
    c.node(906, 120, 348, 122, "Filesystem / Volume (Raw PDFs)", [
        "Raw SEC & VN PDF binaries stay on disk / volume",
        "Referenced by local_pdf_path + content_sha256",
        "Never stored as multi-MB BLOBs in PostgreSQL",
        "API mounts sec_volume read-only in Compose",
        "Enables direct PDF page & bbox crop reopening",
    ], status="ALWAYS ON", emph=True)
    c.node(906, 264, 348, 178, "PostgreSQL 17 (pgvector)", [
        "@deploy/postgres/001–007",
        "001–002: workspaces, OIDC sessions, watchlists, jobs",
        "003–005: evidence_ledgers, filing_chunks (GIN +",
        "  vector(768)), filing_chunk_grants, scenarios",
        "006: filing_metadata + chunk_metadata",
        "007: chunk_text, search_tsv (GIN), vector(768) (HNSW)",
        "CI staging uses postgres:17-alpine (JSON fallback)",
    ], status="001-007", style="dashed", emph=True)
    c.node(906, 464, 348, 172, "Local Index Artifacts (Preserved)", [
        "@data/acceptance-2026-v2/index/",
        "  corpus_chunks.jsonl + embedded_chunks.jsonl",
        "  .npz dense vectors + SQLite FTS5 .sqlite",
        "@.local/vn-pilot/:",
        "  registry.json, cell caches & narrative FTS DBs",
        "@data/processed/qdrant (legacy standalone store)",
    ], status="PRESERVED", style="dotted")

    # Strictly orthogonal connectors in dedicated vertical gutters (x=412, x=856, x=870)
    c.edge([(370, 576), (412, 576), (412, 466), (454, 466)], label="upsert", label_pos=(412, 522), dashed=True, muted=True)
    c.edge([(636, 218), (636, 242)])
    c.edge([(764, 218), (764, 230), (826, 230), (826, 428), (818, 428)], dashed=True, muted=True)
    c.edge([(818, 174), (906, 174)], label="PDF open", label_pos=(862, 162), muted=True)
    c.edge([(818, 456), (870, 456), (870, 354), (906, 354)], label="SQL R/W", label_pos=(862, 405), both_ends=True)
    c.edge([(818, 304), (852, 304), (852, 550), (906, 550)], label="local read", label_pos=(862, 526), muted=True)
    c.edge([(636, 524), (636, 548)], dashed=True, muted=True)

    c.legend(676)
    return c.render()


# ---------------------------------------------------------------------------
# Diagram 0: Compact High-Level Overview (for README.md)
# ---------------------------------------------------------------------------


def build_architecture_overview(theme: Theme) -> str:
    w, h = 920, 510
    t = theme
    stroke = "#8B949E" if t.name == "dark" else "#334155"
    outer_stroke = "#30363D" if t.name == "dark" else "#CBD5E1"
    box_bg = "#0D1117" if t.name == "dark" else "#FFFFFF"
    line_col = "#6E7681" if t.name == "dark" else "#64748B"

    parts: list[str] = [
        f'<rect x="0" y="0" width="{w}" height="{h}" fill="{t.bg}" rx="8"/>',
        f'<rect x="16" y="16" width="{w - 32}" height="{h - 32}" fill="none" stroke="{outer_stroke}" stroke-width="1" rx="8"/>',
    ]

    def box(x: int, y: int, bw: int, bh: int, title: str, subtitle: str) -> None:
        parts.append(
            f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" rx="8" '
            f'fill="{box_bg}" stroke="{stroke}" stroke-width="1.4"/>'
        )
        cx = x + bw / 2
        parts.append(
            f'<text x="{cx:.1f}" y="{y + 28}" text-anchor="middle" font-family="{FONT_SANS}" '
            f'font-size="15.5" font-weight="600" fill="{t.text_primary}">{escape(title)}</text>'
        )
        parts.append(
            f'<text x="{cx:.1f}" y="{y + 47}" text-anchor="middle" font-family="{FONT_MONO}" '
            f'font-size="10.2" fill="{t.text_muted}">{escape(subtitle)}</text>'
        )

    def line(pts: list[tuple[int, int]]) -> None:
        pstr = " ".join(f"{px},{py}" for px, py in pts)
        parts.append(
            f'<polyline points="{pstr}" fill="none" stroke="{line_col}" stroke-width="1.35" stroke-linejoin="miter"/>'
        )

    box(44, 36, 832, 60, "Interfaces", "Local UI (NDJSON)  ·  Enterprise Pilot API (OIDC/RBAC)  ·  MCP stdio (10 tools)  ·  Excel (.xlsx)")
    box(44, 130, 832, 60, "Agent Orchestration", "Question Plan  ·  ComplexityRouter (FAST / RESEARCH / UNSUPPORTED)  ·  LangGraph Fan-Out")
    box(44, 226, 404, 60, "Structured Lookup", "FinancialCellIndex · SEC XBRL · VN VAS")
    box(472, 226, 404, 60, "Document Retrieval", "pgvector HNSW + GIN FTS · Local .npz/FTS5 · MiniLM")
    box(44, 320, 404, 60, "Financial Computation", "Python Decimal DAG · Note & Disclosure Readers")
    box(472, 320, 404, 60, "Evidence Verification", "EvidenceLedger · Fail-Closed Gate · Conditional Groq")
    box(44, 416, 264, 60, "Storage Layer", "PostgreSQL 17 (pgvector) · Local PDFs")
    box(328, 416, 264, 60, "Data Ingestion", "SEC iXBRL · PDF Tables · PaddleOCR")
    box(612, 416, 264, 60, "Evaluation & CI", "Frozen V2 · M6 · VN80 · GitHub Actions")

    # Clean orthogonal connectors matching the reference structure
    # Row 1 -> Row 2
    line([(460, 96), (460, 130)])
    # Row 2 -> Row 3 split
    line([(460, 190), (460, 208)])
    line([(246, 226), (246, 208), (674, 208), (674, 226)])
    # Row 3 -> Row 4
    line([(246, 286), (246, 320)])
    line([(674, 286), (674, 320)])
    # Row 4 -> Row 5 (clean bus connecting Computation/Verification to Storage, Ingestion, Evaluation)
    line([(246, 380), (246, 398), (674, 398), (674, 380)])
    line([(176, 398), (176, 416)])
    line([(460, 398), (460, 416)])
    line([(744, 398), (744, 416)])
    line([(176, 398), (744, 398)])

    body = "\n  ".join(parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" role="img" aria-label="FiSco High-Level System Architecture">\n'
        f"  {body}\n</svg>\n"
    )


def main() -> None:
    generators = {
        "fisco-architecture-overview": build_architecture_overview,
        "fisco-system-architecture": build_system_architecture,
        "fisco-runtime-verification": build_runtime_verification,
        "fisco-storage-migration": build_storage_migration,
    }
    for stem, fn in generators.items():
        for theme in (LIGHT, DARK):
            out = ASSETS_DIR / f"{stem}-{theme.name}.svg"
            out.write_text(fn(theme), encoding="utf-8")
            print(f"Wrote {out.relative_to(ASSETS_DIR.parents[1])} ({out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
