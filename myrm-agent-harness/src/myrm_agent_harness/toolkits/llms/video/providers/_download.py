"""Download of a finished video from a provider-returned URL.

[INPUT]
- core.security.http.secure_fetch::secure_get / ContentTooLargeError (POS: SSRF-protected download with a streaming size cap)

[OUTPUT]
- fetch_video(): the response of a successful, size-capped download

[POS]
The one place the video adapters download a result. The URL comes from the provider's response body, so it is
untrusted: the SSRF shield and the size cap apply, and a failed download surfaces as an httpx status error whose
code lets the job runner tell a transient failure from a refusal.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx

from myrm_agent_harness.core.security.http.secure_fetch import ContentTooLargeError, secure_get

if TYPE_CHECKING:
    from ..models import VideoGenerationConfig

_URL_PREVIEW_CHARS = 80


async def fetch_video(
    url: str,
    config: VideoGenerationConfig,
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Download ``url`` within the config's size cap; raise ``ValueError`` when oversized, a status error on HTTP >= 400.

    ``headers`` carry the credential of a download only the provider's own host serves. They travel with the request
    itself, so a redirect to another origin drops them (``secure_get`` filters every hop).
    """
    try:
        response = await secure_get(
            url,
            timeout=config.timeout_seconds,
            headers=headers,
            max_content_length=config.max_download_bytes,
        )
    except ContentTooLargeError as exc:
        raise ValueError(
            f"Video exceeds max download size (>{config.max_download_bytes} bytes): {url[:_URL_PREVIEW_CHARS]}"
        ) from exc
    if response.status_code >= 400:
        raise httpx.HTTPStatusError(
            f"Failed to download video from {url[:_URL_PREVIEW_CHARS]}: HTTP {response.status_code}",
            request=httpx.Request("GET", url),
            response=response,
        )
    return response
