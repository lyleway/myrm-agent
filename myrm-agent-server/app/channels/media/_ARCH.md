# media/

## Overview
Media download system with streaming, validation, retry, cache, sticker visual understanding, image enrichment for multimodal LLM vision input, and structured contact/vCard parsing.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Media download system with streaming, validation, retry, cache, and sticker vision. | — |
| cache.py | Core | Media download cache with LRU eviction. | ✅ |
| config.py | Config | Media download configuration; exposes shared `MAX_FORWARD_DOWNLOAD_BYTES` cap for cross-channel forwarding flows. | ✅ |
| contact_enrichment.py | Core | vCard contact attachment parsing (2.1/3.0/4.0) and enrichment; stores `metadata["contact_cards"]` for LLM context injection. | ✅ |
| downloader.py | Core | Core media downloader with streaming, SSRF-pinned fetch (`secure_fetch`), retry, cache, and metrics. The streamed request carries the target's `extensions`, so a pinned HTTPS hop is verified against the logical host name rather than the pinned IP. A handed-in `http_client` must carry no default headers of its own (`ValueError` at construction, names only): the URLs come from message content, so a credential on the client would go to every host they or their redirects name; a provider whose client carries a token lets the downloader make its own (`async with MediaDownloader()`), and `tests/architecture/test_media_downloader_client_injection.py` limits which providers still hand one in. | ✅ |
| exceptions.py | Core | Media download exceptions. | ✅ |
| image_enrichment.py | Core | Image attachment download via SSRF-safe `secure_get`, compression, and local file caching for multimodal LLM vision input. Owns the cache lifetime: receiving a cached image again restarts its age, and `sweep_channel_image_cache` removes files not received for `CHANNEL_IMAGE_RETENTION_DAYS` (30). It runs in the daily context cleanup job and once at server startup (`sweep_channel_image_cache_at_startup`, a maintenance-daemon task in a worker thread), because a machine that is off at 03:00 would never reach the daily job. | ✅ |
| document_enrichment.py | Core | PDF/Office download and text extraction for IM; stores `metadata["document_text_blocks"]` (honors `extractDocumentText`). | ✅ |
| progress.py | Core | Progress callback protocol for media downloads. | ✅ |
| retry.py | Core | Retry policy for media downloads. | ✅ |
| ssrf_target.py | Core | Resolves a media URL into the `SecureHttpTarget` the downloader streams: redirects followed hop by hop with SSRF checks (`follow_redirects`), or one pinned hop, or the URL untouched when `validate_ssrf` is off. | ✅ |
| sticker_vision.py | Core | Sticker visual understanding via Vision model with LRU cache. | ✅ |
| video_enrichment.py | Core | Video attachment detection and metadata enrichment for channel router. | ✅ |
| validators.py | Core | Media download validators. | ✅ |

## Key Dependencies

- `utils`
- `vision.fallback_engine` (for sticker image-to-text conversion)
- `channels.types` (for InboundMessage, MediaType)
