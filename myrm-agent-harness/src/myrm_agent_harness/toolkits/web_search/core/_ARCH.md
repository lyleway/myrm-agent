# core/

## Overview
Shared data models, exception hierarchy, and error classification for web search.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Re-exports common types, exceptions, error helpers | ✅ |
| common.py | Core | SearchResult (names the provider that served it) and Citation data models | ✅ |
| exceptions.py | Core | Web search exception hierarchy with format_for_llm; SearchAPIError text carries status and code but never the user query, so classifiers cannot read the query as a failure signal; `SearchFailureKind` (config or auth, account state, rate limited, transient) is the kind of a failure and `ErrorContext.kind` states it once, where the context is built, and the hint line `format_for_llm` gives for an account-state failure says no retry or reworded query helps; `SearchConfigError` is a missing credential or endpoint, or a key the provider turned away (`SearchConfigError.key_rejected`, whose wording the retry and message classifiers read as a credential no retry fixes) | ✅ |
| error_handling.py | Core | Search failure classification and ErrorContext SSOT; `failure_kind` is the one reading of a failure into its `SearchFailureKind`: the kind an adapter declared stands, otherwise the status and the structure decide before a word does, and a quota word on a failure without a status reads as a throttle, never as the account's state; the retry, chain-cooldown and terminal-stop predicates are one-line tests of that kind; `is_config_or_auth_failure` is the one test of whether a search failed for a reason only the owner of its configuration can fix, for the circuit breaker, the step's fault side and the Settings probe alike; a 402 answer marks the account depleted whatever the body says, whether the status sits on the exception or in the context of the `SearchAPIError` that `WebSearcher` wraps it in; a wrapping context keeps the whole context an adapter's own `SearchAPIError` recorded (status, code, body and kind); `is_gateway_fallback_failure` decides from a failure's own status and text whether a search that failed through the gateway is retried with the user's own provider key, and `failure_sentence` words the failure for the model, with no decision reading it: the account's own state is one fixed sentence (`ACCOUNT_STATE_SENTENCE`, free of provider names, statuses and the words the loop guard reads as sandbox probing) and the rest is read from the failure's own words; `is_config_or_auth_context` names the failure no retry fixes by its kind (a missing key never reaches a server and so has no status, and an adapter raises a `SearchConfigError` for a key the provider turned away with some other status), and reads the bare status 401/403 only for a context that declares no kind, and `batch_failure_context` / `chain_failure_context` choose the context an `AllQueriesFailedError` carries: a rejected credential decides a batch of queries, and a chain is settled only when every hop was tried and turned away by its credential or configuration | ✅ |

## Dependencies

- `utils.text_cleaner`
