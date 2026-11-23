# Graphify for FilingScope

Graphify is installed as a local coding-agent aid. It maps Python and frontend code symbols, imports, calls, and cross-file relationships. It is not part of FilingScope's runtime, retrieval index, Windows package, or financial answer pipeline.

The project-scoped Codex skill is under `.codex/skills/graphify/`; `AGENTS.md` tells coding agents when to query the map. The `graphifyy` CLI was installed with `uv tool` and Codex integration was registered with `graphify install --platform codex --project`. On this workstation, restart the shell after `uv tool update-shell` before using `graphify` by name.

The local build uses `--code-only`. Its graph excludes filing PDFs, benchmark labels and receipts, docs, and user-local model experiments. Read `docs/` directly for architectural decisions, benchmark interpretation, cohort history, and acceptance requirements. Verify graph-reported relationships in source before modifying product behavior.

`graphify-out/` is ignored by Git, so each checkout can build its own local graph. The current build was created with Graphify 0.9.111 and contains 3,866 code nodes, 14,819 post-build edges, and 141 communities. Its HTML visualization was skipped to keep generated output small. A focused query found `answer_question → SpecialistResearchGraph → ComplexityRouter`.

The current diagnostic found no missing or dangling endpoints. It reported 1,077 same-endpoint relation variants collapsed in the post-build graph, so some parallel edge types are not preserved. Graph paths can omit relationship detail; verify them against source.

## Build or refresh

```powershell
uv tool install graphifyy
graphify install --platform codex --project
graphify extract . --code-only --no-cluster --out .
graphify cluster-only . --no-label --no-viz --graph graphify-out/graph.json
```

After code edits, refresh the AST map and community structure without an LLM backend:

```powershell
graphify update . --no-cluster
graphify cluster-only . --no-label --no-viz --graph graphify-out/graph.json
```

Useful focused queries:

```powershell
graphify explain answer_question --graph graphify-out/graph.json
graphify path answer_question ComplexityRouter --undirected --graph graphify-out/graph.json
graphify query "retrieval calls and evidence verification" --seed answer_question --context calls --context references --depth 3 --budget 1200 --graph graphify-out/graph.json
```

Graphify's relationships are a navigation aid, not a substitute for tests or source review. Code changes still follow the normal FilingScope verification and acceptance gates.
