# FiSco Local SEC MCP Server

FiSco exposes its unified SEC discovery and official-evidence service (`src/runtime/live_sec.py`) over **stdio** via the Model Context Protocol (MCP). External agents and the FiSco web/CLI app share the exact same content-addressed `SourceCache`, 2 req/s rate limit, `knowledge_as_of` cutoff enforcement, and PFGC reservation guard.

## Tools

| Tool | Purpose |
|---|---|
| `sec_find_filings` | Point-in-time filing discovery (`10-K`, `10-Q`, `8-K`, and `/A` amendments) with historical `filings.files` pagination and amendment links. |
| `sec_search_evidence` | Bounded topical search (EFTS + official submissions fallback; max 2 accessions + 2 exhibits) returning official HTML citations (`section`, `quoted_span`, `official_url`, `content_sha256`). |
| `sec_read_evidence` | Read verified HTML evidence blocks from one official SEC accession with explicit HTML locators (`page: null`). |
| `sec_answer_question` | Answer a point-in-time SEC financial question (single-issuer, multi-issuer comparison, explicit period or latest, or 8-K disclosure) with verified cells, fact-bound HTML/XBRL locators, source hashes, and a stable `evidence_fingerprint`. |
| `sec_peer_grid` | Build an 8-quarter (12-quarter history) verified peer grid across 8 KPIs with standalone-quarter YTD derivation, fiscal comparability flags, and amendment policies. |
| `sec_explain_margin_change` | Reconcile a historical margin change to quantified or qualitative management disclosures, with exact source locators. |

## MCP Client Configuration (Copyable)

Replace `"/path/to/fisco"` with the absolute path to your local `fisco` checkout (for example, `"C:\\path\\to\\fisco"` on Windows or `"/Users/you/projects/fisco"` on macOS/Linux). If your MCP client does not inherit a `PATH` containing `uv`, use the absolute path to `uv` (`uv.exe` on Windows) as `"command"`.

```json
{
  "mcpServers": {
    "fisco-sec": {
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/fisco",
        "run",
        "--locked",
        "--extra",
        "mcp",
        "python",
        "-m",
        "scripts.run_sec_mcp"
      ],
      "env": {
        "SEC_USER_AGENT": "FiSco Research your-email@example.com"
      }
    }
  }
}
```

> **Optional official Python `mcp` SDK:** `src/mcp/sec_server.py` automatically uses `mcp.server.fastmcp.FastMCP` when `mcp` is installed (`uv sync --extra mcp`), and falls back cleanly to a standards-compliant stdio JSON-RPC 2.0 handler when running in locked offline environments.

## Parity Smoke (No Groq API Key Required)

Verify that the **App (`/api/research`)**, **CLI (`LiveSecService`)**, and **MCP stdio server** resolve the same Cisco question to the exact same accession and source SHA-256:

```powershell
.venv\Scripts\python.exe -m scripts.verify_live_sec_parity --knowledge-as-of 2026-11-24
```
