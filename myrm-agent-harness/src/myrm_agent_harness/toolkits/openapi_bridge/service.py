"""OpenAPI Bridge service.

One enabled OpenAPI service: the endpoints an agent may use, the executor that calls them, and the two ways the agent
reaches them.

[INPUT]
- mcp.structured_tool::SafeStructuredTool (POS: reserved-name-safe StructuredTool subclass)
- utils.token_estimation::estimate_tools_schema_tokens (POS: wire schema token estimate)
- .config::OpenAPIServiceConfig, ParsedEndpoint (POS: configuration models)
- .spec_parser::ParsedSpec (POS: parsed spec intermediate representation)
- .http_executor::OpenAPIExecutor (POS: HTTP request executor)
- .endpoint_tool::describe_endpoint (POS: what an endpoint looks like to a reader)
- .request_mapping::split_arguments (POS: arguments to request parts)
- .errors::OpenAPICallError (POS: structured call failure)

[OUTPUT]
- OpenAPIService: direct tools, script-facing endpoint descriptions, structured call, schema token estimate

[POS]
The unit the agent factory routes. A service small enough is bound as direct tools whose result is text; a larger one
is offered to scripts as functions whose result is the parsed response, and a failed call is an exception. Both go
through the same executor, so retries, credentials and the SSRF policy are identical.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping

from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.mcp.structured_tool import SafeStructuredTool
from myrm_agent_harness.utils.token_estimation import estimate_tools_schema_tokens

from .config import OpenAPIServiceConfig, ParsedEndpoint
from .endpoint_tool import EndpointTool, describe_endpoint
from .errors import OpenAPICallError
from .http_executor import OpenAPIExecutor
from .request_mapping import split_arguments
from .spec_parser import ParsedSpec

logger = logging.getLogger(__name__)

_WORST_CASE_SENDS_AFTER_RETRIES = 1
"""One credential renewal may resend a request after the retry loop has spent its attempts."""


class OpenAPIService:
    """The selected, non-deprecated endpoints of one OpenAPI service behind one executor."""

    def __init__(self, config: OpenAPIServiceConfig, spec: ParsedSpec) -> None:
        base_url = config.base_url or spec.base_url
        if not base_url:
            raise ValueError(f"No base URL available for service '{config.name}'")

        selected = set(config.selected_endpoints)
        self._config = config
        self._endpoints = [
            endpoint
            for endpoint in spec.endpoints
            if not endpoint.deprecated and (not selected or endpoint.operation_id in selected)
        ]
        self._by_operation = {endpoint.operation_id: endpoint for endpoint in self._endpoints}
        self._executor = OpenAPIExecutor(
            base_url=base_url,
            auth_config=config.auth,
            service_name=config.name,
            timeout=config.request_timeout,
            max_retries=config.max_retries,
        )

    @property
    def name(self) -> str:
        return self._config.name

    @property
    def description(self) -> str:
        """The description the user wrote for this service; empty when none."""
        return self._config.description

    @property
    def endpoint_count(self) -> int:
        """How many endpoints the service offers once the user's selection and deprecation are applied."""
        return len(self._endpoints)

    @property
    def call_budget_seconds(self) -> float:
        """The longest one call may take: every send times out, plus a credential-renewal resend."""
        sends = self._config.max_retries + 1 + _WORST_CASE_SENDS_AFTER_RETRIES
        return self._config.request_timeout * sends

    def direct_descriptions(self) -> list[EndpointTool]:
        """The endpoints as direct tools are named: ``{service}_{operation_id}``."""
        return [describe_endpoint(f"{self.name}_{ep.operation_id}", ep) for ep in self._endpoints]

    def script_descriptions(self) -> list[EndpointTool]:
        """The endpoints as script functions are named: the bare ``operation_id`` inside the service's own skill."""
        return [describe_endpoint(ep.operation_id, ep) for ep in self._endpoints]

    def direct_schema_tokens(self) -> int:
        """The tokens the endpoints cost when bound as direct tools: the number the real tools measure, without
        building them."""
        return estimate_tools_schema_tokens(
            [
                {"name": tool.name, "description": tool.description, "parameters": tool.args_schema}
                for tool in self.direct_descriptions()
            ]
        )

    def direct_tools(self) -> list[BaseTool]:
        """One tool per endpoint; each returns the response as text."""
        tools: list[BaseTool] = []
        for endpoint, description in zip(self._endpoints, self.direct_descriptions(), strict=True):
            try:
                tools.append(
                    SafeStructuredTool(
                        name=description.name,
                        description=description.description,
                        args_schema=description.args_schema,
                        coroutine=self._text_caller(endpoint),
                    )
                )
            except (TypeError, ValueError) as exc:
                logger.warning("Failed to create tool for %s: %s", description.name, exc)
        logger.info(
            "Generated %d tools for OpenAPI service '%s' (%d endpoints available)",
            len(tools),
            self.name,
            len(self._endpoints),
        )
        return tools

    async def call(self, operation_id: str, arguments: Mapping[str, object]) -> object:
        """Call one endpoint and return its parsed response.

        Raises:
            OpenAPICallError: the operation is unknown, the arguments cannot form a request, the request is refused
                by the SSRF policy or gets no answer
            OpenAPIHttpError: the service answered with a status of 300 or more
        """
        endpoint = self._by_operation.get(operation_id)
        if endpoint is None:
            raise OpenAPICallError(f"Unknown operation '{operation_id}' of service '{self.name}'")
        try:
            parts = split_arguments(endpoint, arguments)
        except TypeError as exc:
            raise OpenAPICallError(str(exc)) from exc
        return await self._executor.call(
            method=endpoint.method,
            path=endpoint.path,
            path_params=parts.path_params or None,
            query_params=parts.query_params or None,
            body=parts.body,
        )

    def _text_caller(self, endpoint: ParsedEndpoint) -> Callable[..., Awaitable[str]]:
        async def call_as_text(**arguments: object) -> str:
            parts = split_arguments(endpoint, arguments)
            return await self._executor.execute(
                method=endpoint.method,
                path=endpoint.path,
                path_params=parts.path_params or None,
                query_params=parts.query_params or None,
                body=parts.body,
            )

        return call_as_text
