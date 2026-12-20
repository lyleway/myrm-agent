# core/

## Overview
Shared data models, exception hierarchy, and error classification for web search.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Re-exports common types, exceptions, error helpers | ✅ |
| common.py | Core | SearchResult (names the provider that served it) and Citation data models | ✅ |
| exceptions.py | Core | Web search exception hierarchy with format_for_llm; SearchAPIError text carries status and code but never the user query, so classifiers cannot read the query as a failure signal; `SearchConfigError` is a missing credential or endpoint, or a key the provider turned away (`SearchConfigError.key_rejected`, whose wording the retry and message classifiers read as a credential no retry fixes) | ✅ |
| error_handling.py | Core | Search failure classification and ErrorContext SSOT; `is_config_or_auth_failure` is the one test of whether a search failed for a reason only the owner of its configuration can fix, for the circuit breaker, the step's fault side and the Settings probe alike; a 402 answer marks the account depleted whatever the body says, whether the status sits on the exception or in the context of the `SearchAPIError` that `WebSearcher` wraps it in; a wrapping context keeps the status an adapter's own `SearchAPIError` recorded; `is_gateway_fallback_failure` decides from a failure's own status and text whether a search that failed through the gateway is retried with the user's own provider key, and `failure_sentence` words the failure for the model and the logs, with no decision reading it; `is_config_or_auth_context` names the failure no retry fixes (status 401/403, or the `SearchConfigError` error code that a missing key leaves because it never reaches a server and that an adapter raises for a key the provider turned away with some other status), and `batch_failure_context` / `chain_failure_context` choose the context an `AllQueriesFailedError` carries: a rejected credential decides a batch of queries, and a chain is settled only when every hop was tried and turned away by its credential or configuration | ✅ |

## Dependencies

- `utils.text_cleaner`
