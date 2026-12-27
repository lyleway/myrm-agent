# utils/

## Overview
LLM toollayer: JSON handles, modelparameter, log

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | LLM toollayer: JSON handles, modelparameter, log | — |
| tool_argument_recovery.py | Core | Tool-argument JSON recovery for malformed LLM output. `parse_tool_call_arguments_with_recovery` takes a `stream_complete` flag: `False` (provider stopped mid-generation, or never reported a finish) refuses every close-the-JSON repair and returns `strategy="truncated_stream_unverified", safe=False`, because closing partial JSON fabricates a valid-looking object missing unstreamed fields. Independent of that flag, a completion that would close a value cut off *inside a string* (path, command, file body) is refused with `strategy="truncated_mid_value", safe=False`: the closed prefix parses but is a shorter, valid-looking value (a truncated path or command is not a smaller version of the same request). Cuts at a number, literal, key or container boundary remain completable. | ✅ |
| truncated_json.py | Core | Pure helpers for truncated JSON: `close_truncated_json` terminates open strings and containers, completes number/literal tails and drops dangling keys; `ends_inside_string` reports whether the cut landed inside a string value. No I/O. | ✅ |
| json_document.py | Core | `is_json_document`: whether text parses to a JSON object or array (optionally inside a markdown fence), on the same grounds as the structured-output parser; the structured-output chain uses it to decide whether reasoning may stand in for an empty answer. No I/O. | ✅ |
| structured_output.py | Core | `StructuredOutputMixin`: the one `with_structured_output` of `TransportChatModel`, `KeyPoolLLM` and `PrivacyRoutingModel` (`ManagedLLM` hands it to its main model), so a caller is asked the same way whichever model it holds. For a Pydantic schema the format reaches the model three ways at once: provider JSON mode, the schema's format instructions at the tail of the last human message (the system prompt and earlier turns stay as they are, so a provider's prompt-prefix cache still hits), and a parser that raises on anything that is not that JSON; any other schema (dict, dataclass, none) keeps JSON mode and the lenient JSON parser, since nothing validates its shape. An answer that comes back empty is settled before it is parsed, as a step of the same chain: the model's reasoning stands in when it is itself a JSON document, otherwise the model is asked once more. The binding leaves `response_format` out for a model that rejects it; `model_name_of` names that model, and a wrapper that routes overrides which one (`PrivacyRoutingModel` names its cloud model, because the binding is made before a turn picks a backend). LangChain's default (a tool named after the schema, bound with `tool_choice="any"`, which `bind_tools` normalizes to `auto`, so a model may answer in prose) is not used. | ✅ |
| model_kwargs.py | Core | Model-parameter compatibility: drop the keys a caller lists, drop `response_format` for unsupported models (qwen-plus), and apply the Kimi function-calling temperature floor. | ✅ |
| model_utils.py | Core | Model introspection — three-state context window extraction from BaseChatModel (`resolve_model_context_window` / `get_model_context_limit`: prioritizes bound `resolved_metadata` window and `resolved_metadata.identity.qualified_id` via `resolve_catalog_window` before falling back to wire name; a chat model that serves requests through other chat models declares them by deriving from `WrapsChatModels` and implementing `wrapped_models()`, and its window is the smallest one the models behind it state, `None` when none does), and the documented per-response output ceiling of a model (`get_model_output_ceiling`) with `clamp_budget_to_model_ceiling`, which limits an upward output-budget adjustment to that ceiling and never below a budget the provider already accepted | ✅ |
| logger.py | Core | LLM API request/response logging utility. Provides detailed LLM API call logging with toggle sup | ✅ |
| proxy.py | Core | Egress proxy utilities: URL normalization (socks to socks5), credential masking, URL validation with link-local/IMDS SSRF protection (probe targets too; the metadata endpoints are the shared `utils.url_utils` definitions), HTTP status discrimination, and connectivity probing with TTL caching. | ✅ |

## Key Dependencies

- `core`
- `utils`
