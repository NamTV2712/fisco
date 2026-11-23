## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.

Rules:
- When graphify-out/graph.json exists, run `graphify query "<question>"` before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. Read raw files only for lines the graph or an earlier read already located. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. When the answer is under a Markdown heading, `graphify section "<heading>"` prints that section's text, so the .md need not be opened. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- Dirty graphify-out/ files are expected after hooks or incremental updates; dirty graph files are not a reason to skip graphify. Only skip graphify if the task is about stale or incorrect graph output, or the user explicitly says not to use it.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update . --no-cluster`, then `graphify cluster-only . --no-label --no-viz --graph graphify-out/graph.json`; this refreshes the local map without semantic labeling calls.

### FilingScope graph scope

- The local graph is built with `--code-only`; it maps code symbols and relationships, but excludes project docs, financial filings, benchmark labels, `.local/` receipts, and user-local model experiments. For architecture decisions, milestones, evaluation results, or data provenance, inspect the relevant files under `docs/` directly.
- Treat graph edges as navigation hints. Confirm implementation details in source and tests before changing runtime behavior; Graphify can report inferred edges and the graph can lag behind code.
- `graphify-out/` is local and ignored by Git. Rebuild it in a fresh checkout before relying on graph queries.
- On Windows, if `graphify` is not on the current shell PATH, restart the shell after `uv tool update-shell`, or invoke `C:\Users\Nam\.local\bin\graphify.exe` for this workstation.
- To update without model calls, run `graphify update . --no-cluster`, then `graphify cluster-only . --no-label --no-viz --graph graphify-out/graph.json`.
