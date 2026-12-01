# providers/

## Overview

httpx implementations of harness `FetchEscalationProvider` for Jina Reader and Firecrawl scrape.

## Files

| File | Role | I/O/P |
|------|------|-------|
| jina.py | Jina Reader GET provider (optional API key, free tier default) | ✅ |
| firecrawl.py | Firecrawl v2 scrape POST provider (keyless free tier or API key); a custom `api_base` passes `endpoint_policy.py` first | ✅ |
| endpoint_policy.py | Custom L4 endpoint policy: scheme, userinfo and key-inheritance rules, the cloud metadata endpoints (the shared `utils.url_utils` definitions, refused even with confirmed network isolation), DNS-pinned IP validation, hosted disable env | ✅ |

Both providers run `async_validate_url_for_ssrf` on the page URL before outbound requests.
