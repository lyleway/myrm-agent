# providers/

## Overview
Search provider adapters, orchestration, and priority-ordered failover chain.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Re-exports WebSearcher, SearchServiceConfig, RestSearch, search_provider_chain | ✅ |
| web_searcher.py | Core | Multi-provider search orchestrator with cache, coalescing, retry, and Document output; fills provider defaults the caller left unset (SearxNG language/categories/safesearch; Exa `contents.highlights`); maps the query's `site:` operators and the agent's `time_range` into the parameters of its own provider (`resolve_site_operators`, `resolve_time_range`); stamps each result with the provider that served it before the result enters the cache; the search cache key carries the factory's `credential_scope_digest` of the credential the request is billed and answered under; `SearchServiceConfig.provider_names` lists the providers a request through a config can reach (chain hops, else its own service), and an all-empty search names the `time_range` as a possible cause only when one of them maps the requested `time_range`; when every query fails, the `AllQueriesFailedError` carries the context that decided the batch (`batch_failure_context`); a search that failed through the gateway with an outage, a timeout or missing credit is retried once with the user's own key (`is_gateway_fallback_failure`) | ✅ |
| search_service_factory.py | Core | Builds the concrete search client (native or REST, direct or gateway-routed) from a provider config, rejects missing credentials up front, and is the sole owner of the credential identity: `describe_credential_scope` reports the scope the routing decision implies (gateway token endpoint plus the direct key a routed request can fall back to) and `credential_scope_digest` is the single digest the result cache and the quota cooldown both address | ✅ |
| rest_search.py | Core | REST search client: sends an adapter-built request, maps non-2xx answers to a status-carrying error (or, when the adapter recognises the provider turning the key away, to `SearchConfigError`) and rows to SearchResult | ✅ |
| search_adapters.py | Core | Per-provider request and response shapes for perplexity, tavily, exa_ai, parallel_ai, google_pse, dataforseo, firecrawl, searxng, brave, serper; an adapter whose provider turns a key away with something other than 401 or 403 (brave 422 `SUBSCRIPTION_TOKEN_INVALID`, google_pse 400 `API_KEY_INVALID`) also recognises that answer from its body (`is_key_rejection`) | ✅ |
| volcengine_doubao_search.py | Core | Volcengine Search Infinity native adapter; an HTTP failure keeps its status in the `SearchAPIError` context, which is how a rejected key reads as one after `WebSearcher` wraps the error, and an error envelope under HTTP 200 whose code is `invalid_api_key` becomes a `SearchConfigError`; any other error envelope declares the failure kind its documented `CodeN` names (account state for 10403, 10406, 10408, 10409 and 10412, rate limited for 700429, transient for 10500 and 10501), and a code the table does not name is read from its words like any other failure | ✅ |
| chain.py | Core | Priority-ordered provider chain runner: any failed hop or empty result list advances to the next provider within a wall-clock budget (all providers empty ends as an empty answer, not an error), passes the query and the agent's `time_range` to every hop unmapped so each hop's searcher maps the `site:` operators and the time range for its own provider, and every hop but the last yields after half of the remaining budget so a hung provider cannot starve the rest; quota and rate-limit failures cool the hop down under `quota_tracker_key` (provider slug plus the unguessable fingerprint of the credential the hop is billed under) whose depleted and rate-limited states both expire, so one exhausted account never benches a sibling key or a replacement key on the same slug; a chain every hop of which failed ends with the context of its failures (`chain_failure_context`), so a missing or rejected key on every hop reads as one to whoever stops the run's further searches | ✅ |

## Dependencies

- `web_search.core.common`, `web_search.core.error_handling`, `web_search.core.exceptions`
- `web_search.providers.search_service_factory` (credential identity of a hop: scope and digest)
- `web_search.coalescing` (result cache and in-flight coalescing of provider calls)
- `web_search.processing`
