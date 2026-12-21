"""Volcengine Doubao Web Search adapter (Search Infinity / Torchlight API).

Uses API Key auth against the official feedcoop search endpoint.
Reference: bytedance/agentkit-samples skills/byted-web-search/scripts/web_search.py

[INPUT]
- infra.tls_compat::create_httpx_client (POS: TLS-compatible httpx client factory)
- web_search.core.common::SearchResult (POS: Unified search result dataclass)
- web_search.core.error_handling::build_search_error_context (POS: Search error context builder)
- web_search.core.exceptions::SearchAPIError, SearchConfigError, SearchFailureKind (POS: Search exception types)
- web_search.providers.rest_search::SearchHTTPError (POS: A provider answer with a non-2xx status)

[OUTPUT]
- VolcengineDoubaoSearch: native search client for slug volcengine_doubao

[POS]
Native search provider adapter alongside rest_search.py (not a separate toolkit). The service reports most failures
in an error envelope under HTTP 200, so an envelope that says the key is unknown is the one answer that turns the key
away without a 401 or 403; it surfaces as a ``SearchConfigError`` like every other refused key. The other envelope
codes carry the provider's own verdict on the account or the load, which the adapter alone can read: a table of
numeric codes declares the failure kind of each, and a code the table does not name is left to the shared inference.
"""

from __future__ import annotations

import json
import logging

import httpx

from myrm_agent_harness.infra.tls_compat import create_httpx_client
from myrm_agent_harness.toolkits.web_search.core.common import SearchResult
from myrm_agent_harness.toolkits.web_search.core.error_handling import build_search_error_context
from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    ErrorContext,
    SearchAPIError,
    SearchConfigError,
    SearchFailureKind,
)
from myrm_agent_harness.toolkits.web_search.providers.rest_search import SearchHTTPError

logger = logging.getLogger(__name__)

_PROVIDER = "volcengine_doubao"
_API_KEY_URL = "https://open.feedcoopapi.com/search_api/web_search"
_KEY_REJECTED_CODE = "invalid_api_key"
# The numeric codes of the error envelope whose meaning the provider documents, by the kind each asks of the caller.
# An account that is out of quota or points, not enabled for the service or on a plan the request does not fit stays so
# until its owner acts; a throttled request is asked again after a short wait; a service fault is asked again at once.
_ENVELOPE_KINDS: dict[int, SearchFailureKind] = {
    10403: SearchFailureKind.ACCOUNT_STATE,
    10406: SearchFailureKind.ACCOUNT_STATE,
    10408: SearchFailureKind.ACCOUNT_STATE,
    10409: SearchFailureKind.ACCOUNT_STATE,
    10412: SearchFailureKind.ACCOUNT_STATE,
    700429: SearchFailureKind.RATE_LIMITED,
    10500: SearchFailureKind.TRANSIENT,
    10501: SearchFailureKind.TRANSIENT,
}
_TRAFFIC_TAG_HEADER = "X-Traffic-Tag"
_TRAFFIC_TAG_VALUE = "myrm_web_search"
_MAX_WEB_COUNT = 50


def _envelope_kind(error: dict[str, object]) -> SearchFailureKind | None:
    """The kind the table declares for an error envelope, or None for a code it does not name.

    ``CodeN`` is the number of the error; ``Code`` is that number as a string or a name, so its number is read only
    when ``CodeN`` names nothing the table knows.
    """
    for candidate in (error.get("CodeN"), error.get("Code")):
        text = str(candidate).strip()
        if text.isdecimal() and (kind := _ENVELOPE_KINDS.get(int(text))) is not None:
            return kind
    return None


def _failure_context(
    exc: BaseException,
    body: dict[str, object],
    *,
    error_code: str | None = None,
    kind: SearchFailureKind | None = None,
) -> ErrorContext:
    return build_search_error_context(
        exc,
        query=str(body.get("Query", "")),
        provider=_PROVIDER,
        attempt_index=0,
        error_code=error_code,
        kind=kind,
    )


class VolcengineDoubaoSearch:
    """Volcengine Search Infinity client (API Key authentication)."""

    def __init__(
        self,
        api_key: str,
        *,
        timeout_seconds: int | None = 20,
        api_base: str | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("volcengine_doubao search requires api_key")
        self.api_key = api_key.strip()
        self.api_base = (api_base or _API_KEY_URL).rstrip("/")
        self.timeout_seconds = timeout_seconds or 20

    async def search(self, query: str, num_results: int = 5, **kwargs: object) -> list[SearchResult]:
        count = min(max(num_results, 1), _MAX_WEB_COUNT)
        body = self._build_body(query=query, count=count, extra=kwargs)
        payload = await self._post_search(body)
        return self._parse_results(payload)

    def _build_body(self, *, query: str, count: int, extra: dict[str, object]) -> dict[str, object]:
        search_type = str(extra.get("search_type") or extra.get("SearchType") or "web")
        body: dict[str, object] = {
            "Query": query,
            "SearchType": search_type,
            "Count": count,
        }
        if search_type == "web":
            need_summary = extra.get("need_summary", extra.get("NeedSummary", True))
            body["NeedSummary"] = bool(need_summary)

        time_range = extra.get("time_range") or extra.get("TimeRange")
        if isinstance(time_range, str) and time_range.strip():
            body["TimeRange"] = time_range.strip()

        auth_level = extra.get("auth_level") or extra.get("AuthInfoLevel")
        if isinstance(auth_level, int) and auth_level > 0:
            body["Filter"] = {"AuthInfoLevel": auth_level}

        query_rewrite = extra.get("query_rewrite") or extra.get("QueryRewrite")
        if query_rewrite is True:
            body["QueryControl"] = {"QueryRewrite": True}

        return body

    async def _post_search(self, body: dict[str, object]) -> dict[str, object]:
        headers = {
            "Content-Type": "application/json",
            _TRAFFIC_TAG_HEADER: _TRAFFIC_TAG_VALUE,
            "Authorization": f"Bearer {self.api_key}",
        }
        body_str = json.dumps(body, ensure_ascii=False)
        try:
            async with create_httpx_client(timeout=float(self.timeout_seconds)) as client:
                response = await client.post(
                    self.api_base,
                    headers=headers,
                    content=body_str.encode("utf-8"),
                )
        except httpx.TimeoutException as exc:
            raise SearchAPIError("Volcengine search request timed out", context=_failure_context(exc, body)) from exc
        except httpx.HTTPError as exc:
            raise SearchAPIError(f"Volcengine search HTTP error: {exc}", context=_failure_context(exc, body)) from exc

        status = response.status_code
        if status >= 400:
            context = _failure_context(SearchHTTPError(_PROVIDER, status, response.text), body, error_code=str(status))
            summary = "rate limited (429)" if status == 429 else f"failed with HTTP {status}"
            raise SearchAPIError(f"Volcengine search {summary}", context=context)

        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            raise SearchAPIError(
                "Volcengine search returned invalid JSON", context=_failure_context(exc, body)
            ) from exc

        if not isinstance(data, dict):
            raise SearchAPIError(
                "Volcengine search returned unexpected payload",
                context=_failure_context(Exception("non-object JSON"), body),
            )

        error_meta = data.get("ResponseMetadata")
        error = error_meta.get("Error") if isinstance(error_meta, dict) else None
        if isinstance(error, dict):
            code = str(error.get("Code", ""))
            message = str(error.get("Message", ""))
            if code == _KEY_REJECTED_CODE:
                raise SearchConfigError.key_rejected(_PROVIDER)
            context = _failure_context(
                Exception(f"API Error [{code}]: {message}"),
                body,
                error_code=code or None,
                kind=_envelope_kind(error),
            )
            raise SearchAPIError(f"Volcengine search API error [{code}]: {message}", context=context)

        return data

    def _parse_results(self, data: dict[str, object]) -> list[SearchResult]:
        result_block = data.get("Result")
        if not isinstance(result_block, dict):
            return []

        web_results = result_block.get("WebResults")
        if not isinstance(web_results, list):
            return []

        parsed: list[SearchResult] = []
        for item in web_results:
            if not isinstance(item, dict):
                continue
            title = str(item.get("Title") or "Untitled")
            link = str(item.get("Url") or "")
            snippet = str(item.get("Snippet") or "")
            summary_raw = item.get("Summary")
            summary = str(summary_raw).strip() if summary_raw else None
            if not snippet and summary:
                snippet = summary[:500]
            publish_time = item.get("PublishTime") or item.get("PublishedTime")
            date = str(publish_time).strip() if publish_time else None

            site_name_raw = item.get("SiteName")
            site_name = str(site_name_raw).strip() if site_name_raw else None
            auth_raw = item.get("AuthInfoDes")
            authority_description = str(auth_raw).strip() if auth_raw else None

            parsed.append(
                SearchResult(
                    title=title,
                    link=link,
                    snippet=snippet,
                    date=date,
                    summary=summary,
                    site_name=site_name,
                    authority_description=authority_description,
                )
            )
        return parsed
