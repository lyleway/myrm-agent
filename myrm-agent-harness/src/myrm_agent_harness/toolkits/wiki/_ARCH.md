# wiki/

## Overview
LLM-Wiki toolkit: Karpathy-architecture knowledge base engine. Compiles raw documents into
structured, cross-linked wiki articles with SHA256 incremental caching, FTS5+Qdrant hybrid
search, 3D knowledge graph with LPA community detection, knowledge drift defense, L0/L1
directory sidecars, bottom-up incremental DAG refresh, and LLM-driven wikilink enrichment.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Wiki toolkit entry point; also the server's import path for `fetch_url_markdown` and `SourceLoadError` | ✅ |
| wiki_agent_tools.py | Core | LangChain tool integration: **ingest/query/apply** agent tools (apply writes stage as HITL pending drafts, never publish directly); URL ingest via `pipeline/ingress/publish_url_markdown_ingress`; admin compile/maintain via REST. Auto-compile on ingest, knowledge compounding on query (`archive_queries=False` makes query read only: a caller that must not write to the wiki gets no filing query). Ingest sources are loaded by `source_loader`: a source with no readable text, a path that names no file, and a document beyond the ingest size limits are refused with their reason (`Failed to ingest document: …`) and never written to raw/; splitting runs off the event loop. A path-like `source` is judged by the permission engine as the `file_read` of the file the tool opens (`agent/security/judged_paths.py::contained_read_paths`: the capability fence, the `file_read` rules and the path zones, scheduled runs included), so `knowledge_write` is no way to a file a read is kept from; a URL or a text names no file. | ✅ |
| wiki_tool_descriptions.py | Core | Bilingual (EN/ZH) descriptions of the three agent tools and their locale resolvers, shared by the LangChain tools and the MCP adapter. | ✅ |
| source_loader.py | Core | Source loading for ingestion: `fetch_url_markdown` (FetchEngine only — SSRF guard, subtitle extractors; a page with nothing readable raises `SourceLoadError`, and so does a URL the SSRF guard blocks, because the engine answers a blocked, timed-out or unreachable URL with no document; a page the engine stopped at a sign-in wall says so in the error), `read_local_file` (file parsers where one supports the format; otherwise text through `file_parsers.text_decoding`: UTF-8, UTF-16/32 with a byte-order mark, or a legacy encoding such as GBK identified from the bytes; refusing binary files, text whose encoding cannot be identified reliably, directories and empty files instead of decoding garbage; a text file above four bytes per character of the ingest limit is refused after a bounded read), `looks_like_path` (whether a source is spelled like a file path, judged on the text alone: a root, `~`, `./`, `../` or a drive letter at the start, or one word with an extension a parser reads; the predicate the ingest tool, the MCP adapter and the permission engine's read check use) and `resolve_local_source` (the file a path-like source names, the way the file tools open it: relative to the run's workspace root, `/workspace` as the workspace; a network share or NT namespace path is refused on its text; a path with no file raises a not-found `SourceLoadError` that says how to ingest the text itself; the lookup runs in a worker thread). | ✅ |
| ingest_chunking.py | Core | `split_if_large`: cuts a document above the compile threshold into numbered chunk files next to its original path. One ingest takes at most `MAX_INGEST_CHARS` characters (checked before cutting) and a bounded number of chunks; a document beyond either raises `IngestTooLargeError`, whose message says to split it, and none of it is written. | ✅ |
| mcp_server.py | Surface | MCP adapter exposing wiki tools (`wiki_query_tool`, `wiki_ingest_tool`, `wiki_apply_tool`) to external agents (Claude Code, Cursor) — thin shell over the LangChain tools via `register_wiki_mcp_tools` + request-level ContextVar; ingest is URL/raw-text only on this surface (a source spelled like a local file path gets one refusal whether or not a file exists there, so the surface cannot be used to probe which server files exist). | ✅ |

| Submodule | Description |
|-----------|-------------|
| core/ | Config (purpose, compile strategy), types (ConceptInfo, WikiArticle, CompileResult, SourceSnippet, QueryResult, LintIssue/Result, WikiMetadata), 5-layer physical topology (raw/sources/knowledge/index/deliverables), link syntax SSOT (`link_extraction`: which links a page holds), link resolver SSOT (`link_resolver`: link target → page key, index identity), Related Concepts section SSOT (`related_links`: the one writer of a page's related links), and parsers (LLM response → ConceptInfo) |
| maintenance/ | Linter: health checks, drift/stale detection, knowledge-gap analysis, LLM link enrichment (no LLM auto-write for incomplete articles) |
| diagnostics/ | Deterministic structural lint SSOT |
| pipeline/ | Compiler (parallel batch ingestion, SHA256 cache, auto-retry queue, **survey/** structure scan + facet seed carry-forward, compile phase SSE), **ingress/** (clip fidelity gate refuses empty and navigation-only pages; clip + URL markdown → raw_gate), **contradiction_synthesis/** (CCSP Step 2.5 evolution pages), sidecar builder (L0/L1 bottom-up DAG), cognitive_map (OKF index/log/hot writers), postprocess (backlink generation, metadata persistence), **apply/** (narrow-write SSOT; agent/chat callers stage pending), **raw_gate/** (raw publication gate SSOT), publication gate (WPG SSOT + deterministic fail-closed routing + stale guard + move reindex), pending edits (HITL stage/approve) |
| portability/ | Full vault ZIP export, local git auto-commit and Obsidian `.canvas` text extraction (`vault_archive`, `vault_git`, `obsidian_canvas`) |
| retrieval/ | Indexer (FTS5 hybrid search, one index row per page key, vector upsert/delete, sidecar tiered indexing, weighted graph edges whose targets are resolved to page keys), tokenizer (stemming FTS5 table tokenizer, CJK bigram FTS5 query builder), best_first (priority-queue convergence + raw_claim rerank), graph_store (BFS traversal, federated graph queries, insights), query engine (hot + recent log prefix, index/sidecar/FTS seeds → best-first converge, citation snippet extraction, asset hit fusion), asset_index (wiki/assets caption FTS5 + Qdrant + orphan purge) |

## Key Dependencies

- `web_fetch` (FetchEngine for URL ingestion with YouTube/Bilibili subtitle extraction; its SSRF guard is the only network gate of URL ingestion)
- `file_parsers` (local PDF/Office/image parsing for file ingestion; its supported extensions decide which one-word sources are spelled like a path)
- `core.security.path` + `core.context_vars` (the file the file tools open for a typed path, relative to the run's workspace root; network share and NT namespace paths refused on their text)
- `utils.content_sniff` (tells a binary file from text for files no parser supports)
- `utils` (logger, context_format)
- `web_search` (optional)
- `memory` (auto-archive from conversations)
- `vector` (Qdrant hybrid search)
- `retriever` (RRF fusion)

## Known Boundaries

**Tool descriptions.** `wiki_tool_descriptions.py` is the one text of the wiki tools a model reads: 816 tokens for the three tools, mounted only in a session that turns wiki on (the default tool set holds none; a full tool load is roughly 18,500 tokens). A pure compression that drops repeated and internal sentences and adds no guidance (about −150 tokens, −18%) was checked against two real models on stubbed tools and synthetic data: no wrong, missed or invented action, a few more calls before an ingestion. It is not shipped: it saves about 0.8% of a full tool load, nothing in a default session, and is the one change that moves a cached prompt prefix; the candidate text is not kept in the repository. Reopen it when someone asks to cut the wiki tools' tokens or default sessions begin to mount them. Then every deleted sentence must name where its content now lives (a parameter description, the description, or a refusal in code), the pass rate on the real-model guard scenarios may fall by at most 5 percentage points (lower bound of the 95% interval), and no guidance sentence is added: a candidate that added "retry with 2–4 keywords" and "compilation runs in the background and is not searchable before it finishes", among others, made one model refuse to query a document ingested in an earlier turn (15/24 against 24/24 with the current text, 2026-11-19; the background sentence alone gave 22/24, not significant).
