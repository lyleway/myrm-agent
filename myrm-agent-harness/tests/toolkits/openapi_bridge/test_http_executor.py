"""Tests for openapi_bridge.http_executor module.

Validates HTTP request execution, the path template rule and parameter encoding,
response formatting, and the service's own auth injection.
Credential binding lives in test_http_executor_credentials.py, retry rules in test_http_executor_retry.py.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from myrm_agent_harness.core.security.guards.ssrf import SSRFSecurityError
from myrm_agent_harness.core.security.http.secure_fetch import ContentTooLargeError
from myrm_agent_harness.toolkits.openapi_bridge.config import AuthConfig, AuthType
from myrm_agent_harness.toolkits.openapi_bridge.http_executor import OpenAPIExecutor


class TestPathResolution:
    """Test path parameter substitution."""

    def test_simple_substitution(self):
        result = OpenAPIExecutor._resolve_path("/users/{userId}", {"userId": "123"})
        assert result == "/users/123"

    def test_multiple_params(self):
        result = OpenAPIExecutor._resolve_path("/orgs/{orgId}/teams/{teamId}", {"orgId": "abc", "teamId": "xyz"})
        assert result == "/orgs/abc/teams/xyz"

    def test_no_params(self):
        result = OpenAPIExecutor._resolve_path("/health", {})
        assert result == "/health"

    def test_missing_param_preserved(self):
        result = OpenAPIExecutor._resolve_path("/items/{itemId}", {})
        assert result == "/items/{itemId}"

    @pytest.mark.parametrize(
        ("value", "encoded"),
        [
            ("../admin/delete", "..%2Fadmin%2Fdelete"),
            ("a/b", "a%2Fb"),
            ("x?y=1#z", "x%3Fy%3D1%23z"),
            ("@evil.example", "%40evil.example"),
            ("a b", "a%20b"),
            ("100%", "100%25"),
            ("café", "caf%C3%A9"),
            ("...", "..."),
        ],
    )
    def test_value_is_encoded_as_one_path_segment(self, value: str, encoded: str):
        result = OpenAPIExecutor._resolve_path("/users/{id}/profile", {"id": value})

        assert result == f"/users/{encoded}/profile"

    @pytest.mark.parametrize("template", ["@evil.io/x", ".evil.io/x", "\\@evil.io/x", ":8443/x", "x", "", "{id}/x"])
    def test_template_that_does_not_start_with_a_slash_is_refused(self, template: str):
        with pytest.raises(ValueError, match="must start with '/'"):
            OpenAPIExecutor._resolve_path(template, {"id": "@evil.io"})

    @pytest.mark.parametrize("value", ["", ".", ".."])
    def test_empty_or_dot_segment_value_is_refused(self, value: str):
        with pytest.raises(ValueError, match="path parameter 'id' must not be empty or a dot segment"):
            OpenAPIExecutor._resolve_path("/users/{id}", {"id": value})

    def test_encoded_value_survives_the_http_client_unnormalized(self):
        """A literal ``..`` segment is resolved by the client before the request leaves; the encoded one is not."""
        resolved = OpenAPIExecutor._resolve_path("/users/{id}", {"id": "../admin"})

        assert httpx.URL(f"https://api.example.com{resolved}").raw_path == b"/users/..%2Fadmin"


class TestResponseFormatting:
    """Test response formatting logic."""

    def test_204_no_content(self):
        response = httpx.Response(204, headers={})
        result = OpenAPIExecutor._format_response(response)
        assert result == "Success (204 No Content)"

    def test_json_response(self):
        response = httpx.Response(
            200,
            headers={"content-type": "application/json"},
            text='{"name": "Rex", "type": "dog"}',
        )
        result = OpenAPIExecutor._format_response(response)
        assert '"name": "Rex"' in result
        assert '"type": "dog"' in result

    def test_error_response(self):
        response = httpx.Response(
            404,
            headers={"content-type": "application/json"},
            text='{"error": "not found"}',
        )
        result = OpenAPIExecutor._format_response(response)
        assert result.startswith("Error 404:")

    def test_large_json_truncation(self):
        large_obj = {"data": "x" * 10000}

        response = httpx.Response(
            200,
            headers={"content-type": "application/json"},
            text=json.dumps(large_obj),
        )
        result = OpenAPIExecutor._format_response(response)
        assert "truncated" in result
        assert len(result) < 9000

    def test_plain_text_response(self):
        response = httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            text="Hello World",
        )
        result = OpenAPIExecutor._format_response(response)
        assert result == "Hello World"


class TestExecuteRequest:
    """Test full request execution with mocked httpx."""

    @pytest.mark.asyncio
    async def test_successful_get(self):
        executor = OpenAPIExecutor(
            base_url="https://api.example.com",
            auth_config=AuthConfig(),
            timeout=10.0,
            max_retries=0,
        )

        mock_response = httpx.Response(
            200,
            headers={"content-type": "application/json"},
            text='{"status": "ok"}',
            request=httpx.Request("GET", "https://api.example.com/health"),
        )

        with patch(
            "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request",
            new_callable=AsyncMock,
            return_value=mock_response,
        ) as mock_secure_request:
            result = await executor.execute(method="GET", path="/health")

        assert '"status": "ok"' in result
        mock_secure_request.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_retry_on_5xx(self):
        executor = OpenAPIExecutor(
            base_url="https://api.example.com",
            auth_config=AuthConfig(),
            timeout=10.0,
            max_retries=2,
        )

        error_response = httpx.Response(
            503,
            headers={},
            text="Service Unavailable",
            request=httpx.Request("GET", "https://api.example.com/data"),
        )
        success_response = httpx.Response(
            200,
            headers={"content-type": "application/json"},
            text='{"data": "ok"}',
            request=httpx.Request("GET", "https://api.example.com/data"),
        )

        with patch(
            "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request",
            new_callable=AsyncMock,
            side_effect=[error_response, success_response],
        ) as mock_secure_request:
            result = await executor.execute(method="GET", path="/data")

        assert '"data": "ok"' in result
        assert mock_secure_request.await_count == 2

    @pytest.mark.asyncio
    async def test_max_retries_exhausted(self):
        executor = OpenAPIExecutor(
            base_url="https://api.example.com",
            auth_config=AuthConfig(),
            timeout=10.0,
            max_retries=1,
        )

        error_response = httpx.Response(
            500,
            headers={},
            text="Internal Error",
            request=httpx.Request("GET", "https://api.example.com/fail"),
        )

        with patch(
            "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request",
            new_callable=AsyncMock,
            return_value=error_response,
        ) as mock_secure_request:
            result = await executor.execute(method="GET", path="/fail")

        # The last answer of the service is shown, not just the number of tries: a model needs the status and body.
        assert result == "Error 500: Internal Error"
        assert mock_secure_request.await_count == 2

    @pytest.mark.asyncio
    async def test_network_error_retry(self):
        executor = OpenAPIExecutor(
            base_url="https://api.example.com",
            auth_config=AuthConfig(),
            timeout=10.0,
            max_retries=1,
        )

        success_response = httpx.Response(
            200,
            headers={"content-type": "application/json"},
            text='{"ok": true}',
            request=httpx.Request("GET", "https://api.example.com/data"),
        )

        with patch(
            "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request",
            new_callable=AsyncMock,
            side_effect=[
                httpx.ConnectError("Connection refused"),
                success_response,
            ],
        ) as mock_secure_request:
            result = await executor.execute(method="GET", path="/data")

        assert '"ok": true' in result
        assert mock_secure_request.await_count == 2

    @pytest.mark.asyncio
    async def test_auth_headers_injected(self):
        auth_config = AuthConfig(type=AuthType.BEARER, bearer_token="my-token")
        executor = OpenAPIExecutor(
            base_url="https://api.example.com",
            auth_config=auth_config,
            timeout=10.0,
        )

        mock_response = httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            text="ok",
            request=httpx.Request("GET", "https://api.example.com/protected"),
        )

        with patch(
            "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request",
            new_callable=AsyncMock,
            return_value=mock_response,
        ) as mock_secure_request:
            await executor.execute(method="GET", path="/protected")

        call_kwargs = mock_secure_request.call_args[1]
        assert "Authorization" in call_kwargs["headers"]
        assert call_kwargs["headers"]["Authorization"] == "Bearer my-token"

    @pytest.mark.asyncio
    async def test_path_params_and_body(self):
        executor = OpenAPIExecutor(
            base_url="https://api.example.com",
            auth_config=AuthConfig(),
        )

        mock_response = httpx.Response(
            201,
            headers={"content-type": "application/json"},
            text='{"id": "new"}',
            request=httpx.Request("POST", "https://api.example.com/users/123/posts"),
        )

        with patch(
            "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request",
            new_callable=AsyncMock,
        ) as mock_secure_request:
            mock_secure_request.return_value = mock_response

            await executor.execute(
                method="POST",
                path="/users/{userId}/posts",
                path_params={"userId": "123"},
                body={"title": "Hello"},
            )

        call_args = mock_secure_request.call_args
        assert call_args is not None
        assert call_args.args[2] == "https://api.example.com/users/123/posts"
        assert call_args.kwargs["json"] == {"title": "Hello"}

    @pytest.mark.asyncio
    async def test_encoded_path_value_reaches_the_request_url(self):
        executor = OpenAPIExecutor(base_url="https://api.example.com", auth_config=AuthConfig())
        mock_response = httpx.Response(200, text="ok", request=httpx.Request("POST", "https://api.example.com/x"))

        with patch(
            "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request",
            new_callable=AsyncMock,
            return_value=mock_response,
        ) as mock_secure_request:
            await executor.execute(method="POST", path="/users/{id}", path_params={"id": "../admin/delete"})

        assert mock_secure_request.call_args.args[2] == "https://api.example.com/users/..%2Fadmin%2Fdelete"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("value", ["", ".", ".."])
    async def test_dot_segment_value_sends_nothing(self, value: str):
        executor = OpenAPIExecutor(base_url="https://api.example.com", auth_config=AuthConfig())

        with patch(
            "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request",
            new_callable=AsyncMock,
        ) as mock_secure_request:
            result = await executor.execute(method="DELETE", path="/users/{id}/profile", path_params={"id": value})

        assert result == "Error: path parameter 'id' must not be empty or a dot segment"
        mock_secure_request.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_close(self):
        executor = OpenAPIExecutor(
            base_url="https://api.example.com",
            auth_config=AuthConfig(),
        )
        mock_client = AsyncMock()
        mock_client.is_closed = False
        executor._client = mock_client

        await executor.close()
        mock_client.aclose.assert_called_once()
        assert executor._client is None


class TestExecuteExceptions:
    """Test exception handling in request execution."""

    @pytest.mark.asyncio
    async def test_ssrf_blocked(self):
        executor = OpenAPIExecutor(
            base_url="https://api.example.com",
            auth_config=AuthConfig(),
            timeout=10.0,
        )
        with patch(
            "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request",
            new_callable=AsyncMock,
            side_effect=SSRFSecurityError("blocked"),
        ):
            result = await executor.execute(method="GET", path="/data")

        assert "Blocked by SSRF policy" in result

    @pytest.mark.asyncio
    async def test_response_too_large(self):
        executor = OpenAPIExecutor(
            base_url="https://api.example.com",
            auth_config=AuthConfig(),
            timeout=10.0,
        )
        with patch(
            "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request",
            new_callable=AsyncMock,
            side_effect=ContentTooLargeError("too big"),
        ):
            result = await executor.execute(method="GET", path="/data")

        assert "exceeded the download size limit" in result


class TestFormattingEdgeCases:
    """Test remaining response formatting branches."""

    def test_plain_text_truncated(self):
        response = httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            text="x" * 5000,
        )
        result = OpenAPIExecutor._format_response(response)
        assert "truncated" in result
        assert len(result) < 4500

    def test_plain_text_error_response(self):
        response = httpx.Response(
            500,
            headers={"content-type": "text/plain"},
            text="boom",
        )
        result = OpenAPIExecutor._format_response(response)
        assert result == "Error 500: boom"
