# openapi_bridge/

## Overview
OpenAPI Bridge toolkit. Provides zero-code REST API integration via OpenAPI 3.x
and Swagger 2.0 specifications. Parses specs, generates LangChain StructuredTool
instances with namespace isolation, and handles HTTP execution with authentication.
One `OpenAPIService` serves two readers of the same endpoints: a model that calls
direct tools and reads text, and a script that calls functions and receives the parsed
response (a failed call is an exception).

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | OpenAPI Bridge toolkit entry point. Exports bridge facade, config models, and parser functions. | ✅ |
| config.py | Config | Configuration models: OpenAPIServiceConfig, AuthConfig, AuthType, ParsedEndpoint (carries the parameter schema and the bounded response excerpt). | ✅ |
| errors.py | Core | `OpenAPICallError` / `OpenAPIHttpError(status, reason, body)`: what the structured call raises. | ✅ |
| spec_parser.py | Core | OpenAPI 3.x / Swagger 2.0 parser. Fetches remote specs via `core.security.http.secure_fetch`. | ✅ |
| auth.py | Core | Authentication resolver: API Key, Bearer, Basic, OAuth2 client_credentials. Caches OAuth2 tokens. | ✅ |
| http_executor.py | Core | Async HTTP executor via `secure_request` (SSRF + redirect-safe). One dispatch (path: the template must start with `/`, each value percent-encoded as one segment, an empty value or `.`/`..` refused; the assembled URL must keep the base URL's origin; auth: own `AuthConfig` or the one bound ephemeral user credential; timeout; retry of GET/HEAD/OPTIONS only; one renewal resend after a 401) behind two tracks: `execute` answers text for a model, `call` answers the parsed response for a script and raises on a status of 300 or more. | ✅ |
| param_schema.py | Core | Merged per-endpoint parameter JSON Schema extraction (path/query/body) with local `$ref` inlining via `mcp.schema.normalize::flatten_json_schema`. A parameter keeps its own description, examples and (Swagger 2.0) inline `format`/`enum`/`items`/bounds. | ✅ |
| response_schema.py | Core | Bounded structural excerpt of the success response schema (depth 4, 40 properties per object, 120 nodes; types, names and required names only). | ✅ |
| endpoint_tool.py | Core | `EndpointTool` / `describe_endpoint`: the name, description, input schema and output shape one endpoint presents. The one source of direct tools, the routing token estimate and script function documents. | ✅ |
| request_mapping.py | Core | `split_arguments`: flat arguments (coerced against the parameter schema) → path values, query values and body of one request. Shared by both tracks. | ✅ |
| service.py | Core | `OpenAPIService`: selected, non-deprecated endpoints behind one executor; `endpoint_count`, `direct_tools()`, `script_descriptions()`, `direct_schema_tokens()` (equals what the built tools measure), structured `call()`, `call_budget_seconds`. | ✅ |
| tool_generator.py | Core | `generate_tools` and the `OpenAPIBridge` facade (spec cache, `load_service`, `get_tools`). Direct tools are `SafeStructuredTool`s (from `mcp.structured_tool`) so an endpoint parameter named `config`/`run_manager` is never swallowed by langchain-core's `_run`/`_arun`. | ✅ |

## Key Dependencies

- `httpx` — async HTTP client
- `PyYAML` — YAML spec parsing
- `pydantic` — configuration models
- `langchain_core` — StructuredTool base

## Architecture

```
OpenAPIServiceConfig (user config)
        │
        ▼
   spec_parser.py ──► ParsedSpec (endpoints, tags, base_url)
        │
        ▼
  tool_generator.py ──► OpenAPIService (service.py)
        │                    │
        │      ┌─────────────┴─────────────┐
        │      ▼                           ▼
        │  direct tools                structured call
        │  (text result)               (parsed result, exception on failure)
        ▼      │                           │
   http_executor.py ◄── auth.py ◄──────────┘
        │
        ▼
   HTTP Response → text (execute) | parsed value or exception (call)
```

## Design Decisions

1. **Parallel to MCP, not nested**: OpenAPI Bridge is a separate toolkit alongside MCP.
   Both produce `list[BaseTool]` consumed by the same ToolRegistry.

2. **Namespace isolation**: Tool names use `{service_name}_{operation_id}` pattern to
   prevent collisions when multiple OpenAPI services are configured.

3. **Endpoint selection**: Users choose specific endpoints rather than importing all.
   Prevents token explosion on large APIs (e.g., Stripe has 300+ endpoints).

4. **OAuth2 token caching**: Tokens cached until 90% of expiry time to minimize
   token refresh roundtrips.

5. **Swagger 2.0 support**: Internal conversion to unified representation enables
   supporting legacy APIs without dual code paths.

6. **Schema-driven parameter extraction & coercion**: `param_schema.py` merges
   path/query/body parameters (OpenAPI 3.x `parameters` + `requestBody`, Swagger 2.0
   `in: body`) into a per-endpoint JSON Schema (`ParsedEndpoint.param_schema`) with
   path/query key sets for exact dispatch. Local `$ref` pointers
   (`#/components/schemas/...`, `#/components/parameters/...`,
   `#/components/requestBodies/...`, `#/definitions/...`, Swagger 2.0 top-level
   `#/parameters/...`) are resolved inline via `flatten_json_schema` (shared with
   MCP schema normalization) plus `param_schema.py`'s own pointer walker;
   unresolvable external refs degrade to permissive schemas so strict providers never
   receive a bare `$ref`. `endpoint_tool.py` builds the tool's `args_schema` from this
   schema (an endpoint without parameters gets an explicit empty object schema) and
   `request_mapping.split_arguments` runs `coerce_arguments_by_schema` (shared with MCP, from
   `mcp/schema/coerce.py`) on LLM-emitted arguments before dispatch — string `"25"` →
   `int 25`, big-int precision preserved, float-form whole literals (`"25.0"`, `"1e3"`,
   `"9007199254740993.0"`) → exact `int` via `Decimal` (never rounded through
   `float()`), non-finite values (`inf`/`nan`/absurd exponents) kept as strings — so
   strict typed APIs never receive stringified or precision-lost numbers. Schema-less
   specs fall back to the legacy path-only / method-based dispatch. Body parameters
   declared as primitives/arrays (spec `body` param, `_body`, `request_body`) are sent
   as the request body directly, never wrapped — residual string bodies go verbatim
   unless they parse to a JSON container (weak-model stringified objects); query values
   serialize by type (objects/arrays → compact JSON, booleans → lowercase, scalars →
   plain string) and null values are omitted from the query string.

7. **Ephemeral User Credentials Propagation**: `OpenAPIExecutor` reads `user_credentials_ctx`
   and sends the context-bound user token as a Bearer token only when all three hold:
   the service has no authentication of its own (`AuthType.NONE`), the credential's issuer
   equals the service name exactly, and the service base URL is HTTPS on a host the credential
   lists in `allowed_hosts` (`EphemeralUserCredential.allows_host`: exact host, or `*.domain`
   for subdomains). Nothing is matched by substring and a service's own `AuthConfig` is never
   replaced. The matched credential is renewed through its refresh callback before sending when
   it is expiring and once after a 401; the resend after a 401 answers for itself, so a 5xx to
   it is returned, never fed back into the retry loop.

8. **Retry and replay**: A 5xx or a dropped connection does not say whether the server already
   acted, so only GET, HEAD and OPTIONS are sent again (`max_retries`); POST, PUT, PATCH and
   DELETE are sent once. The one resend after a renewed 401 is the exception: the service
   rejected the first copy before acting.

9. **Path template and parameter encoding**: The request URL is the base URL followed by the
   spec's path template, and the credential bound to the service's host travels with it. A
   template that does not start with `/` would continue the base URL's host instead of a path
   (`@host/x`, `.host/x`, `x`) and move the request, and that credential, to another host; it
   is refused with an error result and nothing is sent. A leading `/` ends the authority, so
   nothing after it can change the host. Each substituted value is percent-encoded with no safe
   characters, so `/`, `?`, `#` and `@` cannot add segments or reach the query or the host.
   An empty value or a dot segment (`.`, `..`) is refused with an error result and nothing is
   sent: HTTP clients and servers resolve `..` to the parent path in every spelling. The
   assembled URL is then checked once more against the base URL's origin (scheme, host, port),
   so the host stays the base URL's even if the template check is weakened later.

10. **Turn1 direct budget**: A service bound as direct tools costs `direct_schema_tokens()` in
   every request, so it is measured together with the agent's MCP servers against one pool
   (`agent/_factory/direct_budget.py`: 15,000 tokens, none for a known window of at most 32,768
   tokens while scripts can run). The services that do not fit are demoted whole to scripts,
   largest first: each becomes one skill (`agent/skills/mcp/openapi_skill.py`) whose functions are
   its endpoints, so a large API works instead of failing the assembly. A skill is called from a
   script, so an agent that cannot run scripts is refused (`external_tools_require_shell`) rather
   than handed functions it can never call.

11. **Turn1 load failure**: When one or more OpenAPI services are enabled but loading produces
   zero tools (bad spec, auth, or endpoint selection), `load_openapi_services` raises
   `ConfigIncompleteError` (`openapi_load_failed`) — no silent zero-tool agent.

12. **Two tracks, one dispatch**: `execute` returns text a model can read (JSON pretty-printed and
   clipped, a failure is text starting with `Error`). `call` returns what a script can compute on:
   the decoded JSON value, the text of a non-JSON body, or `None` for an empty one; nothing is
   clipped, and a failure is an exception (`OpenAPIHttpError` carries `status`, `reason` and the
   parsed `body`; `OpenAPICallError` covers a refused host, an oversized body, a refused path template or value
   and no answer) so a value that comes back is always the service's data. Retry, credential
   renewal and the SSRF policy live in the shared `_dispatch`, so the tracks cannot disagree.
   When retries are exhausted the last answer of the service is reported, not an attempt count.

13. **Script skill**: A service routed to scripts is a skill whose functions are named
   `mcp__{service}__{operation}` like an MCP tool, so the gates that judge a script's call by name
   (spend guard, approval, agent scope) read it like one. The skill's config carries the longest one
   call may take (`call_budget_seconds`: every send may time out, plus the one resend after a renewed
   401) as its `execute_timeout`, which sizes the script's run time and the proxy's backstop, and the
   proxy answers each call from `OpenAPIService.call`. Operations whose script names fold to the same
   name keep the first.

14. **Response excerpt**: `response_schema.py` reduces the success response schema (lowest `2xx`,
   else `default`; JSON media only) to types, property names and required names. Prose, enums,
   formats and examples never enter it, because the spec may be untrusted and the excerpt is
   rendered into script documents. Bounded in depth, properties per object and nodes in all:
   what it cannot show is omitted or named by type only, and the documents state that the actual
   result is authoritative.

## Verification

| Layer | Tests |
| --- | --- |
| Routing and assembly | `tests/agent/_factory/test_openapi_routing.py`, `test_external_tools.py`, `test_external_tools_budget.py`, `test_builder_openapi_routing.py`, `tests/integration/test_openapi_fail_loud_integration.py` |
| Script skill | `tests/agent/skills/mcp/test_openapi_skill.py`, `test_proxy_hosted_skill.py`, `test_openapi_skill_full_stack.py` (script → IPC server → proxy → service → real HTTP) |
| Bridge units | `tests/toolkits/openapi_bridge/test_{http_executor_call,response_schema,request_mapping,endpoint_tool,service,param_schema}.py` |
| Executor safety | `tests/toolkits/openapi_bridge/test_http_executor.py` (request execution, path template and value encoding), `test_http_executor_credentials.py` (credential binding, renewal, and every request reaching the base URL's origin), `test_http_executor_retry.py` (only GET, HEAD and OPTIONS are resent) |
| Live HTTP integration | `tests/toolkits/openapi_bridge/test_live_http_integration.py`（`-m integration`：真实本地 HTTP server 全链路——spec fetch → tool 生成 → coercion → 真实请求，服务端类型断言，含 2^53 边界大整数/float-form 字面量无损） |
| Chrome E2E | `myrm-agent-server/tests/e2e/test_openapi_fail_loud_chrome_e2e.py` |
