"""Build the standalone GitHub README diagrams with Python's standard library.

Run python docs/assets/render_pipeline.py from the repository root.
"""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent
MINT, SKY, VIOLET, GOLD = "#58e4bf", "#7cc5ff", "#c1abff", "#ffc579"
WHITE, TEXT, LINE = "#f4f8ff", "#bdd0e2", "#7494ae"
ICONS = {
    "report": "M6 2H16L22 8V26H6Z M16 2V9H22 M10 14H18 M10 19H16",
    "live": "M14 3A11 11 0 1 0 14 25A11 11 0 1 0 14 3 M3 14H25 M14 3C7 10 7 18 14 25C21 18 21 10 14 3",
    "table": "M3 4H25V24H3Z M3 11H25 M3 17H25 M11 11V24",
    "route": "M3 11H10V18H3Z M18 3H25V10H18Z M18 18H25V25H18Z M10 14H14V6H18 M14 14V21H18",
    "calc": "M4 3H24V25H4Z M8 8H20 M8 15H12 M10 13V17 M16 15H20 M8 21H12 M16 21H20",
    "check": "M14 2L24 6V13Q24 21 14 26Q4 21 4 13V6Z M9 13L13 17L20 10",
    "db": "M3 7C3 1 25 1 25 7S3 13 3 7V21C3 27 25 27 25 21V7 M3 14C3 20 25 20 25 14",
    "search": "M12 3A9 9 0 1 0 12 21A9 9 0 1 0 12 3 M19 19L26 26",
}


class Diagram:
    def __init__(self, number, title, label, height):
        self.parts = [f"""<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="{height}"
 viewBox="0 0 1120 {height}" role="img" aria-labelledby="title description">
<title id="title">{escape(title)}</title><desc id="description">{escape(label)}</desc>
<defs>
  <linearGradient id="bg" x2="1" y2="1"><stop stop-color="#11283a"/><stop offset="1" stop-color="#08131f"/></linearGradient>
  <pattern id="dots" width="22" height="22" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r="1" fill="#88c6e9" opacity=".11"/></pattern>
  <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0L10 5L0 10Z" fill="{LINE}"/></marker>
</defs>
<rect width="1120" height="{height}" rx="22" fill="url(#bg)"/>
<rect width="1120" height="{height}" rx="22" fill="url(#dots)"/>
<g font-family="Segoe UI, Arial, sans-serif">"""]
        self.text(36, 42, f"FISCO   /   {number:02}", 17, MINT, 700, mono=True)
        self.text(1084, 42, label.upper(), 16, TEXT, 600, "end", mono=True)
        self.text(34, 91, title, 36, WHITE, 700)

    def text(self, x, y, text, size=18, color=TEXT, weight=400, anchor="start", mono=False):
        font = ' font-family="Consolas, monospace" letter-spacing="1"' if mono else ""
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
                          f'fill="{color}" text-anchor="{anchor}"{font}>{escape(text)}</text>')

    def panel(self, x, y, w, h, color=LINE):
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#112436" '
                          f'stroke="{color}" stroke-opacity=".52" stroke-width="1.5" rx="14"/>')

    def icon(self, x, y, name, color):
        self.parts.append(f'<path transform="translate({x} {y})" d="{ICONS[name]}" fill="none" '
                          f'stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>')

    def card(self, x, y, w, color, title, *lines, icon=None):
        self.panel(x, y, w, 62 + 26 * len(lines), color)
        if icon:
            self.icon(x+19, y+17, icon, color)
        self.text(x+(59 if icon else 20), y+39, title, 22, color, 650)
        for i, line in enumerate(lines):
            self.text(x+20, y+68+i*26, line)

    def arrow(self, path, dashed=False):
        dash = ' stroke-dasharray="6 5"' if dashed else ""
        self.parts.append(f'<path d="{path}" fill="none" stroke="{LINE}" stroke-width="2.3" '
                          f'stroke-linejoin="round" marker-end="url(#arrow)"{dash}/>')

    def save(self, name):
        (OUT / f"fisco-{name}.svg").write_text("\n".join([*self.parts, "</g></svg>", ""]), encoding="utf-8")

def overview():
    d = Diagram(1, "From financial question to cited answer", "System architecture", 650)
    d.panel(36, 122, 1048, 76, MINT)
    d.icon(57, 146, "route", MINT)
    d.text(100, 154, "Local API", 22, WHITE, 650)
    d.text(100, 179, "POST /api/research", 16, MINT, 600, mono=True)
    d.text(378, 154, "Choose the evidence source", 22, WHITE, 650)
    d.text(378, 179, "Question  +  source_mode  +  optional publication cutoff")
    d.arrow("M560 198V220H202Q192 220 192 230V247")
    d.arrow("M560 198V247")
    d.arrow("M560 198V220H918Q928 220 928 230V247")
    d.card(36, 250, 328, MINT, "Frozen SEC", "LangGraph · ComplexityRouter", "Agentic RAG · Hybrid retrieval", "Company Facts and PDF cells", icon="report")
    d.card(396, 250, 328, SKY, "Live SEC", "EDGAR · LiveSecService", "Filings available by cutoff", "XBRL facts and HTML quotes", icon="live")
    d.card(756, 250, 328, VIOLET, "Vietnam VAS", "HOSE or uploaded reports", "Versioned PDFs and OCR", "Statement cells and notes", icon="table")
    d.arrow("M192 390V406Q192 416 202 416H540Q560 416 560 436V442")
    d.arrow("M560 390V442")
    d.arrow("M928 390V406Q928 416 918 416H580Q560 416 560 436V442")
    d.panel(36, 445, 1048, 88, GOLD)
    d.icon(57, 473, "check", GOLD)
    d.text(104, 481, "Each path checks its own evidence", 23, GOLD, 650)
    d.text(104, 510, "Match the issuer, period and scope. Calculate with Decimal. Check the cited source.")
    for cx in (200, 560, 920):
        d.arrow(f"M{cx} 533V563")
    for x, a, b in [(200, "Result", "Answer or reason to abstain"), (560, "Evidence", "Page, cell or filing location"), (920, "Delivery", "NDJSON to the workspace")]:
        d.text(x, 592, a, 21, WHITE, 650, "middle")
        d.text(x, 619, b, anchor="middle")
    d.save("analysis-pipeline")


def ingestion():
    d = Diagram(2, "How new filings become usable evidence", "Ingestion and indexing", 754)
    for x, label, color, icon, heading, first, second, third in [
        (36, "01   PREBUILT", MINT, "report", "SEC snapshot",
         ("Annual report PDFs", "Company Facts at cutoff"),
         ("Verify SHA-256 and extract", "physical pages and chunks"),
         ("Pin facts, text and Nomic", "vectors in a new generation")),
        (396, "02   ON REQUEST", SKY, "live", "EDGAR filings",
         ("Ticker map and submissions", "10-K, 10-Q, 8-K, amendments"),
         ("Resolve CIK and accession", "Read eligible HTML and XBRL"),
         ("Cache original source bytes", "and SHA-256 receipts")),
        (756, "03   ON REQUEST", VIOLET, "table", "Vietnam reports",
         ("HOSE catalog or file upload", "PDF version and release date"),
         ("Read native text or PaddleOCR", "Normalize units and verify cells"),
         ("Keep PDF and cell locations", "Build the narrative index locally")),
    ]:
        d.text(x+3, 140, label, 16, color, 600, mono=True)
        d.card(x, 160, 328, color, heading, *first, icon=icon)
        d.arrow(f"M{x+164} 274v36")
        d.card(x, 313, 328, color, "Prepare", *second)
        d.arrow(f"M{x+164} 427v36")
        d.card(x, 466, 328, color, "Store", *third)
    d.arrow("M200 580V622", dashed=True)
    d.arrow("M920 580V622", dashed=True)
    d.text(560, 611, "Imports at bootstrap or explicit backfill", 17, TEXT, 400, "middle")
    d.panel(36, 625, 1048, 96, MINT)
    d.icon(57, 656, "db", MINT)
    d.text(101, 663, "PostgreSQL 17", 22, MINT, 650)
    d.text(101, 693, "pgvector + GIN")
    d.text(350, 663, "SEC chunks and embeddings  ·  Vietnam filing and cell metadata", 20, WHITE, 600)
    d.text(350, 693, "Raw PDFs and the live EDGAR cache remain on disk.")
    d.save("filing-ingestion")

def orchestration():
    d = Diagram(3, "LangGraph routing and orchestration", "Frozen SEC   /   Agentic RAG", 918)
    d.card(36, 122, 668, MINT, "ComplexityRouter  ·  StateGraph",
           "Rules check issuers, metrics, periods and filing coverage.", "Conditional edges select a path with its own RouteBudget.", icon="route")
    d.arrow("M704 179H737")
    d.card(740, 122, 344, GOLD, "UNSUPPORTED", "No tools on this graph route", "Return the coverage gap")
    d.arrow("M370 236V257H292V285")
    d.arrow("M370 236V257H828V285")
    d.card(36, 288, 512, SKY, "FAST  /  Direct lookup",
           "Up to 4 steps and 2 retrieval calls", "Check XBRL facts or statement cells.", "Search the filing if a required input is missing.")
    d.card(572, 288, 512, VIOLET, "RESEARCH  /  Supervisor + Send",
           "Up to 8 steps and 6 retrieval calls", "Dispatch filing tasks to parallel workers.", "Merge results with structured facts and tables.")
    d.arrow("M292 428V466")
    d.arrow("M828 428V466")
    d.panel(36, 469, 1048, 96, MINT)
    d.icon(57, 501, "search", MINT)
    d.text(103, 508, "EvidenceAnalyst", 23, MINT, 650)
    d.text(103, 537, "Check required inputs, periods and conflicts.")
    d.text(614, 508, "EvidenceLedger", 23, WHITE, 650)
    d.text(614, 537, "Track sources and calculations per request.")
    d.arrow("M236 565V606")
    d.card(36, 609, 314, SKY, "FinancialReasoner", "Compute supported", "formulas with Decimal.", icon="calc")
    d.arrow("M350 666H392")
    d.card(395, 609, 330, VIOLET, "Report writer", "Use approved evidence.", "Groq is optional and capped.")
    d.arrow("M725 666H767")
    d.card(770, 609, 314, MINT, "Claim verifier", "Check the cited claims", "and recompute numbers.", icon="check")
    d.arrow("M927 723V765")
    d.panel(36, 768, 1048, 83, MINT)
    d.text(60, 802, "Release policy", 22, WHITE, 650)
    d.text(60, 831, "At most one correction and recheck")
    d.text(1060, 817, "VERIFIED   /   PARTIAL   /   ABSTAIN   /   REJECTED", 17, MINT, 650, "end", mono=True)
    d.text(560, 891, "FAST can skip calculation. Send uses up to three concurrent workers with a compatible retriever.", 17, TEXT, 400, "middle")
    d.save("langgraph-routing")


def retrieval():
    d = Diagram(4, "Hybrid retrieval in PostgreSQL", "Frozen SEC   /   Ranked search", 701)
    d.panel(36, 125, 1048, 68, SKY)
    d.icon(57, 145, "search", SKY)
    d.text(104, 166, "Scoped query", 22, SKY, 650)
    d.text(310, 166, "Apply the supplied document, market, publication and reporting filters.")
    d.arrow("M560 193V217H290V241")
    d.arrow("M560 193V217H830V241")
    d.card(36, 244, 508, SKY, "Dense  /  Semantic similarity",
           "Nomic Embed Text v1.5  ·  768 dimensions", "pgvector cosine distance  ·  HNSW index")
    d.card(576, 244, 508, MINT, "Sparse  /  Keyword matches",
           "PostgreSQL full-text search  ·  tsvector", "GIN index  ·  ts_rank_cd scoring")
    d.arrow("M290 358V380H180V412")
    d.arrow("M830 358V380H390V412")
    d.card(65, 415, 440, VIOLET, "Reciprocal rank fusion",
           "Group matches by chunk ID.", "Add 1 / (60 + rank) from each list.")
    d.arrow("M505 472H612")
    d.card(615, 415, 469, GOLD, "Optional cross-encoder",
           "Rerank up to 12 leading candidates.", "Keep the remaining hits in rank order.")
    d.arrow("M850 529V575")
    d.panel(36, 578, 1048, 90, MINT)
    d.icon(57, 607, "report", MINT)
    d.text(104, 615, "Top-k evidence", 22, MINT, 650)
    d.text(104, 643, "Return text, scores and source locations to the caller for coverage and citation checks.")
    d.save("hybrid-search")


if __name__ == "__main__":
    overview()
    ingestion()
    orchestration()
    retrieval()
