"""OpenAPI Bridge HTTP Executor.

Executes HTTP requests against OpenAPI endpoints with path parameter encoding,
authentication injection, timeout handling, and retry logic.

[INPUT]
- httpx (POS: async HTTP client)
- .auth::OpenAPIAuthProvider (POS: authentication header resolver)
- .config::AuthConfig / AuthType (POS: authentication configuration of one service)
- core.security.http.secure_fetch::secure_request / ContentTooLargeError (POS: SSRF-protected request execution with size cap)
- core.security.types::EphemeralUserCredential / user_credentials_ctx (POS: security type foundation — ephemeral user credential, the hosts it is bound to, and its context holder)
- utils.url_syntax::parse_outbound_url (POS: canonical spelling of a URL's host, the spelling a credential's allowed hosts are compared in)
- .errors::OpenAPICallError / OpenAPIHttpError (POS: the failures a structured call raises)

[OUTPUT]
- OpenAPIExecutor: Async HTTP request executor for OpenAPI endpoints; ``execute`` answers with text for a model, ``call`` with the parsed body or an exception for a script

[POS]
OpenAPI Bridge HTTP Executor. Handles the actual HTTP call lifecycle:
path template check and param encoding → auth injection → request → retry (GET, HEAD and OPTIONS only) → response parsing.
Both tracks share one dispatch, so retry, credential renewal and the SSRF policy cannot differ between them.
A user credential reaches a request only through a service that has no authentication of its own, under the
service's exact name, and on an HTTPS host the credential lists in ``allowed_hosts``. That host is the base URL's:
the assembled URL is checked against the base URL's origin once more before anything is sent, so a template check
that is weakened later cannot move a request, or the credential on it, to another host.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from myrm_agent_harness.core.security.guards.ssrf import SSRFSecurityError
from myrm_agent_harness.core.security.http.secure_fetch import (
    ContentTooLargeError,
    secure_request,
)
from myrm_agent_harness.core.security.types import EphemeralUserCredential, user_credentials_ctx
from myrm_agent_harness.infra.tls_compat import create_httpx_client
from myrm_agent_harness.utils.url_syntax import parse_outbound_url

from .auth import OpenAPIAuthProvider
from .config import AuthConfig, AuthType
from .errors import OpenAPICallError, OpenAPIHttpError

logger = logging.getLogger(__name__)

_PATH_PARAM_PATTERN = re.compile(r"\{(\w+)\}")
# A 5xx or a dropped connection does not say whether the server already acted, so only methods that change nothing
# when the server sees them twice are sent again; every other method is sent once.
_RETRY_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_REFRESH_MARGIN_SECONDS = 300


@dataclass(frozen=True, slots=True)
class _Reply:
    """What a dispatch got back: the last response of the service (none when it never answered) and the sends made."""

    response: httpx.Response | None
    attempts: int


def _https_hostname(base_url: str) -> str | None:
    """Canonical host of an HTTPS base URL; None for any other scheme or an unparseable URL."""
    target, _ = parse_outbound_url(base_url)
    return target.hostname if target is not None and target.url.startswith("https://") else None


def _origin(url: str) -> tuple[str, str, int | None] | None:
    """Scheme, host and port of a URL, spelled the way httpx sends them; None when it cannot be parsed."""
    try:
        reached = httpx.URL(url)
    except httpx.InvalidURL:
        return None
    return reached.scheme, reached.host, reached.port


class OpenAPIExecutor:
    """Async HTTP executor for OpenAPI endpoint calls.

    Manages an httpx.AsyncClient with configured timeouts and provides
    path parameter encoding, auth header injection, and response parsing.

    Args:
        base_url: API base URL
        auth_config: Authentication configuration
        service_name: Name the service is registered under; the issuer of the user credential it may use
        timeout: Request timeout in seconds
        max_retries: Number of retries on 5xx / network errors of GET, HEAD and OPTIONS requests
    """

    def __init__(
        self,
        base_url: str,
        auth_config: AuthConfig,
        *,
        service_name: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 2,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._auth = OpenAPIAuthProvider(auth_config)
        self._has_own_auth = auth_config.type is not AuthType.NONE
        self._service_name = service_name
        self._https_host = _https_hostname(self._base_url)
        self._base_origin = _origin(self._base_url)
        self._timeout = timeout
        self._max_retries = max_retries
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        """Lazily create the httpx client."""
        if self._client is None or self._client.is_closed:
            self._client = create_httpx_client(
                timeout=self._timeout,
                follow_redirects=False,
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            )
        return self._client

    def _match_user_credential(self) -> EphemeralUserCredential | None:
        """The user credential this service may present, or None.

        Only a service without authentication of its own takes one, only under its exact service name and only on
        an HTTPS host the credential lists in ``allowed_hosts``; nothing is matched by substring.
        """
        if self._has_own_auth or not self._service_name or self._https_host is None:
            return None
        return next(
            (
                cred
                for cred in user_credentials_ctx.get()
                if cred.issuer == self._service_name and cred.allows_host(self._https_host)
            ),
            None,
        )

    @staticmethod
    async def _renewed_token(cred: EphemeralUserCredential, *, trigger: str) -> str | None:
        """A new token from the credential's refresh callback; None without a callback or when it fails."""
        if cred.refresh_callback is None:
            return None
        logger.info("OpenAPIExecutor: %s, refreshing the credential of issuer '%s'", trigger, cred.issuer)
        try:
            renewed = await cred.refresh_callback()
        except Exception as exc:
            logger.error("OpenAPIExecutor: Refresh failed for issuer '%s': %s", cred.issuer, exc)
            return None
        return renewed.token if renewed else None

    async def _bearer_token(self, cred: EphemeralUserCredential) -> str:
        """The credential's token, renewed first when it is expired or about to expire."""
        if cred.expires_at is not None and time.time() > cred.expires_at - _REFRESH_MARGIN_SECONDS:
            return await self._renewed_token(cred, trigger="the token is expiring") or cred.token
        return cred.token

    async def execute(
        self,
        method: str,
        path: str,
        *,
        path_params: dict[str, str] | None = None,
        query_params: dict[str, str] | None = None,
        body: dict[str, object] | list[object] | str | None = None,
        headers: dict[str, str] | None = None,
    ) -> str:
        """Execute an HTTP request and answer with text a model can read.

        Args:
            method: HTTP method (GET, POST, PUT, DELETE, PATCH)
            path: URL path template (e.g. /users/{user_id})
            path_params: Values to substitute in path template
            query_params: URL query parameters
            body: JSON request body
            headers: Additional request headers

        Returns:
            Response body as string (JSON formatted if possible, raw otherwise); a failure is text starting with
            ``Error``.
        """
        try:
            reply = await self._dispatch(method, path, path_params, query_params, body, headers)
        except OpenAPICallError as exc:
            return f"Error: {exc}"
        if reply.response is None:
            return f"Error after {reply.attempts} attempt{'' if reply.attempts == 1 else 's'}"
        return self._format_response(reply.response)

    async def call(
        self,
        method: str,
        path: str,
        *,
        path_params: dict[str, str] | None = None,
        query_params: dict[str, str] | None = None,
        body: dict[str, object] | list[object] | str | None = None,
        headers: dict[str, str] | None = None,
    ) -> object:
        """Execute an HTTP request and answer with the parsed response body, for a script.

        Nothing is truncated or reformatted, and a failure is an exception, never a value: a script that gets a
        value back holds the service's data.

        Returns:
            The decoded JSON value, the text of a non-JSON body, or ``None`` for an empty body.

        Raises:
            OpenAPIHttpError: the service answered with a 3xx, 4xx or 5xx status (redirects are never followed)
            OpenAPICallError: the request was refused by the host, was too large, or got no answer
        """
        reply = await self._dispatch(method, path, path_params, query_params, body, headers)
        response = reply.response
        if response is None:
            raise OpenAPICallError(f"No response after {reply.attempts} attempt{'' if reply.attempts == 1 else 's'}")
        parsed = self._parse_body(response)
        if response.status_code >= 300:
            raise OpenAPIHttpError(response.status_code, response.reason_phrase, parsed)
        return parsed

    async def _dispatch(
        self,
        method: str,
        path: str,
        path_params: dict[str, str] | None,
        query_params: dict[str, str] | None,
        body: dict[str, object] | list[object] | str | None,
        headers: dict[str, str] | None,
    ) -> _Reply:
        """Send the request: path encoding, authentication, retry, and one credential renewal.

        Returns:
            The last response the service sent, whatever its status, or none when no answer ever arrived.

        Raises:
            OpenAPICallError: the path template or a path value is refused, the assembled URL leaves the base URL's
                origin, the SSRF policy blocks the request, or the body is too large
        """
        try:
            resolved_path = self._resolve_path(path, path_params or {})
        except ValueError as exc:
            raise OpenAPICallError(str(exc)) from exc
        url = f"{self._base_url}{resolved_path}"
        if _origin(url) != self._base_origin:
            raise OpenAPICallError("The request URL does not stay on the service's origin")
        method = method.upper()

        merged_headers = {"Accept": "application/json", **await self._auth.get_headers()}
        credential = self._match_user_credential()
        if credential is not None:
            merged_headers["Authorization"] = f"Bearer {await self._bearer_token(credential)}"
            logger.info("OpenAPIExecutor: Injected ephemeral user credentials for issuer '%s'", credential.issuer)
        if headers:
            merged_headers.update(headers)

        merged_query = {**(query_params or {}), **self._auth.get_query_params()}
        client = await self._get_client()

        async def send() -> httpx.Response:
            return await secure_request(
                client,
                method,
                url,
                params=merged_query or None,
                json=body,
                headers=merged_headers,
                timeout=self._timeout,
            )

        attempts = self._max_retries + 1 if method in _RETRY_SAFE_METHODS else 1
        last: httpx.Response | None = None
        for attempt in range(attempts):
            retry_note = ", retrying" if attempt < attempts - 1 else ""
            try:
                response = await send()

                if response.status_code == 401 and credential is not None:
                    renewed = await self._renewed_token(credential, trigger="the service answered 401")
                    if renewed:
                        merged_headers["Authorization"] = f"Bearer {renewed}"
                        # One resend that answers for itself: the service rejected the first copy before acting, but
                        # a 5xx to the resend must not fall into the retry loop below.
                        return _Reply(await send(), attempt + 1)

                if response.status_code < 500:
                    return _Reply(response, attempt + 1)
                last = response
                logger.warning("OpenAPI request %s %s returned %d%s", method, url, response.status_code, retry_note)

            except SSRFSecurityError as exc:
                logger.warning("SSRF policy blocked request: %s", exc)
                raise OpenAPICallError("Blocked by SSRF policy") from exc
            except ContentTooLargeError as exc:
                logger.warning("OpenAPI response body too large: %s", exc)
                raise OpenAPICallError("Response body exceeded the download size limit") from exc
            except httpx.RequestError as exc:
                logger.warning("OpenAPI request %s %s failed: %s%s", method, url, exc, retry_note)

        return _Reply(last, attempts)

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    @staticmethod
    def _resolve_path(path_template: str, params: dict[str, str]) -> str:
        """Substitute path parameters, each one percent-encoded as a single path segment.

        Encoding every reserved character (``/``, ``?``, ``#``, ``@``) keeps a value from adding segments or from
        reaching the query or the authority. An empty value or a dot segment is refused: an empty one addresses the
        collection instead of the item, and a client or a server resolves ``..`` to the parent path, so no spelling
        of it stays inside its segment. The template itself must start with ``/``: it is appended to the base URL,
        and one that does not (``@host/x``, ``.host/x``) would choose the host the request, and any credential on
        it, goes to.

        Raises:
            ValueError: The template does not start with ``/``, or a substituted value is empty, ``.`` or ``..``.
        """
        if not path_template.startswith("/"):
            raise ValueError(f"path template '{path_template}' must start with '/'")

        def replacer(match: re.Match[str]) -> str:
            param_name = match.group(1)
            if param_name not in params:
                return match.group(0)
            value = str(params[param_name])
            if value in {"", ".", ".."}:
                raise ValueError(f"path parameter '{param_name}' must not be empty or a dot segment")
            return quote(value, safe="")

        return _PATH_PARAM_PATTERN.sub(replacer, path_template)

    @staticmethod
    def _parse_body(response: httpx.Response) -> object:
        """The decoded JSON value of a body, its text when it is not JSON, ``None`` when it is empty."""
        body = response.text
        if response.status_code == 204 or not body.strip():
            return None
        if "json" in response.headers.get("content-type", "") or body.lstrip().startswith(("{", "[")):
            try:
                return json.loads(body)
            except json.JSONDecodeError:
                pass
        return body

    @staticmethod
    def _format_response(response: httpx.Response) -> str:
        """Format HTTP response as a human/LLM readable string."""
        status = response.status_code
        content_type = response.headers.get("content-type", "")

        if status == 204:
            return "Success (204 No Content)"

        body = response.text

        # Try to pretty-print JSON responses
        if "json" in content_type or body.strip().startswith(("{", "[")):
            try:
                parsed = json.loads(body)
                # Truncate very large responses
                formatted = json.dumps(parsed, indent=2, ensure_ascii=False)
                if len(formatted) > 8000:
                    formatted = formatted[:8000] + "\n... (truncated)"
                if status >= 400:
                    return f"Error {status}: {formatted}"
                return formatted
            except json.JSONDecodeError:
                pass

        # Plain text response
        if len(body) > 4000:
            body = body[:4000] + "\n... (truncated)"

        if status >= 400:
            return f"Error {status}: {body}"
        return body


__all__ = ["OpenAPIExecutor"]
