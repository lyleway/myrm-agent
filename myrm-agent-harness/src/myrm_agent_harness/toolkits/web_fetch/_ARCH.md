# web_fetch/

## Overview

Single-page web fetch engine with L1 HTTP fetching, optional L4 remote escalation, and full-content delivery that shortens long pages to one shared budget while saving the complete text for `file_read_tool`.

## Submodule Index

| Submodule | Role | Description |
|-----------|------|-------------|
| [engine/](engine/_ARCH.md) | Core | FetchEngine: HTTP fetch entry, cache, batch and remote escalation |
| [processing/](processing/_ARCH.md) | Core | Post-fetch pipeline, markdown, charset detection, full-content delivery, anti-bot |
| [extractors/](extractors/_ARCH.md) | Core | WeChat / Bilibili / YouTube / X fast-paths |
| [fetchers/](fetchers/_ARCH.md) | Core | L1 HTTP fetcher implementation and outbound target guard |
| [router/](router/_ARCH.md) | Core | Per-domain learning metrics and site experience |
| [escalation/](escalation/_ARCH.md) | Core | L4 remote fetch hook |

## Package Root Files (facade only)

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Re-exports FetchEngine and result types | ✅ |
| web_fetch_agent_tools.py | Core | LangChain web_fetch_tool factory; the tool reads pages in full (`urls`, up to 5, plus `reason`; all pages share one budget, the complete text is saved when any page is cut, a PDF or Office file is parsed up to what the saved copy can keep (`stored_copy_capacity()`; with no store the parsed text stays cut at the router's default), and a page whose source hit the fetch size ceiling is named by number in a notice after the untrusted block); every URL passes `_url_gate.validate_urls` first and the tool fetches the canonical spelling it returns; the user's network blocklist is read from the host's current policy on every call (`network_blocklist_provider`), and a call with a non-empty list gets an engine of its own, so a list edited mid-session applies to the next call and no page cached under another list is served; the pages of a full read are labelled with the run's source numbers (`source_indexer_var`), so each label is the index of its source card; the result is `{content, metadata: {sources}}` and nothing else: the tool interceptor lifts the sources out, so the model reads the page text itself, and the saved copy reaches the GUI through `emit_web_fetch_evicted_ref`, not through the result; a page whose head declares RSS or Atom feeds (`FEEDS_KEY` in its Document metadata) ends its block with one `Feeds: <url> | <url>` line, part of the page's text inside the untrusted boundary, so it is cut, stored and numbered with it, and a page without feeds is delivered exactly as before | ✅ |
| _web_fetch_tool_description.py | Core | LLM-visible tool description SSOT (EN/ZH); names the readable document formats (PDF, DOCX, XLSX, PPTX) and never mentions browser tools | ✅ |
| _url_gate.py | Core | `validate_urls` — the gate every URL of a `web_fetch_tool` call passes before any request: unwraps unambiguous model wrappers (Markdown links, matching quotes/angle brackets/backticks, unbalanced trailing parentheses without altering legal RFC 3986 characters), enforces `http`/`https` canonical spelling (`utils/url_syntax.py`, rejecting `ws`/`wss` and malformed URLs), and runs the benchmark hostname blocklist and cloud SSRF + secret-in-URL checks on the canonical host | ✅ |

## L4 Escalation (WFEL)

After local L1 HTTP failure, `FetchEngine._try_escalation` tries injected `FetchEscalationProvider`
chain (Jina then Firecrawl when enabled in server config). Providers bind per agent run via
`escalation/context.py` ContextVar — **not** global singleton mutation.

## Import chain

No module of this package loads the browser toolkit or a browser-driver package when it is imported, so a web_fetch user pays for none of them. `tests/toolkits/web_fetch/test_import_isolation.py` imports every module of the package in a fresh interpreter and fails when a browser module is loaded.

## Tool routing (web_fetch vs browser)

When both tools are mounted: read-only pages → `web_fetch_tool` (CORE); interactive flows → browser tools (EXTENDED). Guidance lives in the Dynamic Hint on `browser_navigate_tool` (`browser/tools/navigate.py`), not System Prompt; the Schema Weaver drops it when `web_fetch_tool` is not mounted, and the `web_fetch_tool` description never mentions browser tools, so it stays correct when none is mounted. Loop Guard provides symmetric fallback suggestions. See `toolkits/browser/BROWSER_SYSTEM.md` §web_fetch 与 browser 分工.

## Deliberate defaults

Each default below is the better side of a measured comparison; the numbers are the reason, so a change to one of them is judged by repeating the same measurement, not by taste.

- **L1 presents Chrome (TLS fingerprint and default headers), not a declared bot identity** (`fetchers/bounded_get.py`). Declaring `Mozilla/5.0 (compatible; <bot>)` without the Chrome TLS fingerprint fetched 56 instead of 59 of 70 home pages and 86 instead of 94 of 122 deep links at L1 (9 lost for good, 3 gained), while the datacentre-egress numbers that could show a gain do not exist. A Safari identity was no better: over three interleaved rounds on 304 pages it read 197, 197 and 195 of them at L1 (at least 1,000 characters of content) against Chrome's 198, 197 and 199, and the pages one identity read in every round and the other in none split 13 to 13 (a one-off probe; no script in this repository reproduces it). The platform fast paths (WeChat, Bilibili, X, YouTube) send the headers their endpoints require either way.
- **robots.txt is not consulted.** The tool reads the pages a user asked the agent to read, one request each, as a browser tab would; it is not a crawler. Obeying robots.txt would refuse 12 of the 98 pages delivered on the measured corpus, and `mp.weixin.qq.com/robots.txt` ends in `Disallow: /`, which would refuse the WeChat articles the tool description advertises. An explicit refusal by the origin (HTTP 403 or 429, a WAF challenge, a bot-verification page served as a 200 such as `Client Challenge` or the Anubis gate) is what the tool honours: the page is reported to the model as `blocked by site` with trusted guidance not to retry through other tools, identities or mirrors (`processing/full_content_delivery.py`).
- **Hidden-text filtering stays at the structural rules** (`hidden`, `aria-hidden`, inline `display:none` and `visibility:hidden`). Extending it to inline `opacity:0`, `sr-only` class names, transparent colour, off-screen position and zero font size deletes real content: on 14 common pages it removed the linear.app headline block (1,559 characters, 18.1%) and 642 characters (22.5%) of openai.com. Injection defence is the untrusted-content wrapper around every page body, not text filtering.
- **No query-conditioned extraction.** A page is returned whole under one shared budget, with the complete text saved for `file_read_tool`, and the tool takes no question argument. Selecting passages by embedding and rerank ties extraction to cloud models and does not select better passages. A local BM25 selection driven by a required `questions` argument, measured on a simulator and not on production prompts, cuts model calls on needle questions by 43.5% (4.71 to 2.66 per question) and billed input by 52.0%, with no significant change in answer accuracy (238/246 to 242/246); its optional form is used in 11% of runs, and ordinary multi-step reading already delivers 94.7% of the needles. The argument adds 15 tokens bare, 66 with a 47-token field description and 87 with a 21-token sentence in the tool description as well, to the 183-token `web_fetch_tool` definition of every request (counted as `tests/architecture/test_tool_wire_budget_gate.py` counts). The simulator stops a run at 8 steps where production's agent defaults to 100, so its saving is not a production figure.

## Key Dependencies

- `httpx`
- `[web]` optional: `curl_cffi` (L1 bounded download), `youtube-transcript-api`
