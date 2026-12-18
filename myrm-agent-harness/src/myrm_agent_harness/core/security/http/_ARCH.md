# core/security/http/

## Overview
SSRF-protected outbound HTTP primitives shared by harness toolkits, agent pipeline, and server media download.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Re-exports secure fetch and redirect guard APIs. | — |
| redirect_guard.py | Core | Outbound HTTP redirect credential protection. `extract_origin` (default port 80/443 normalization), `is_same_origin`, `is_sensitive_header` (standard RFC keys + wildcard regex: the names recognised as credentials), `strip_sensitive_headers_on_redirect` (a hop within one origin keeps every header; a hop to another origin, or to one that cannot be told, keeps only the credential-free `_CROSS_ORIGIN_SAFE_HEADERS`, so a vendor key name no pattern knows is dropped too; blocks HTTPS->HTTP downgrade while a recognised credential is present), and `create_mcp_redirect_guard_event_hooks` (httpx/httpx2 client hooks for MCP transports; judges by credential name only). | ✅ |
| secure_fetch.py | Core | DNS-pinned HTTP with manual redirect loop (`secure_get`, `secure_request`, `resolve_secure_http_target`) and per-hop cross-origin header filtering (`strip_sensitive_headers_on_redirect`, judged against the previous hop in both `secure_request` and `resolve_secure_http_target`). Credentials must travel in `headers`: headers set on the `client` itself are merged by httpx into every hop and are out of the filter's reach. `secure_get`/`secure_request` accept `max_content_length` to abort oversized bodies mid-stream (`ContentTooLargeError`); defaults to `DEFAULT_MAX_CONTENT_LENGTH` (20 MB) unless `None` is passed to disable. With `truncate=True` a body over the cap is cut at the cap and the stream abandoned instead of raising, for callers that need only the start of a page. `resolve_secure_http_target` returns a `SecureHttpTarget` for callers that stream the final hop themselves: its `extensions` carry the TLS server name of a pinned HTTPS hop (dialed at an IP literal) and go to httpx with `request_url` and `headers`, else the certificate is checked against the IP. `parse_allowed_internal_hosts` reads `MYRM_ALLOWED_INTERNAL_HOSTS` in canonical spelling, the form the SSRF guard compares hosts in; an entry that names no host stays as written and exempts nothing. | ✅ |

## Key Dependencies

- `core/security/guards/ssrf.py` — `async_pin_url`, `SSRFSecurityError`
- `httpx` — HTTP client

## Consumers

- `agent/context_management/pipeline/processors/media_resolver.py`
- `agent/skills/market/installers/zip_installer.py`
- `agent/skills/market/helpers.py`
- `agent/hooks/executor.py`
- `toolkits/cron/delivery.py`
- `toolkits/openapi_bridge/spec_parser.py`, `http_executor.py`
- `toolkits/wiki/pipeline/ingress/asset_store.py`
- `toolkits/llms/image/models.py` (result URL download)
- `toolkits/llms/media_inputs.py` (http(s) references of the unified media input resolver)
- `toolkits/llms/video/providers/google_provider.py`, `minimax_provider.py`, `qwen_provider.py` (API result download URLs)
- `myrm-agent-server/app/channels/media/image_enrichment.py`
- `myrm-agent-server/app/channels/media/ssrf_target.py` (the streamed target of `MediaDownloader`)
- `myrm-agent-server/app/channels/providers/feishu/sdk/client.py` (`download_url`)
- `myrm-agent-server/app/api/integrations/llms/` (model discovery)
- `myrm-agent-server/app/services/kanban/kanban_attach_handler.py`
- `myrm-agent-server/app/services/webui/og_metadata.py` (link preview fetch, `truncate=True`)

Browser Playwright navigation uses `toolkits/browser/navigation/ssrf_guard.py` (`async_pin_url`, not httpx).
`toolkits/web_fetch/fetchers/target_guard.py` (`FetchTargetGuard`) is the per-hop policy of the web_fetch HTTP fetcher, judged in the canonical spelling of each hop URL: `async_vetted_addresses` under the cloud policy (the HTTP fetcher connects only to those addresses while the URL keeps the host name, `toolkits/web_fetch/fetchers/connection_pin.py`), host classification under local mode (the literal host plus loopback / link-local / metadata DNS answers; the addresses a name was judged on are the ones it is dialed at). The HTTP fetcher requests every hop, the entry URL included, in the spelling it judged (`FetchTargetGuard.canonical_url`). The same guard judges the user's network blocklist on every hop before it is requested (`assert_not_blocklisted`), whether or not the SSRF shield is on.
