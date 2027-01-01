"""Search provider adapters and orchestration.

[INPUT]
- providers.chain::search_provider_chain (POS: Executes N-provider priority chain with wall-clock budget, per-hop allowance for hung providers, hand-over on empty answers, and self-healing quota auto-skip; cooldowns are scoped per credential, never per provider slug)
- providers.rest_search::RestSearch (POS: REST client for the keyed search providers, loaded on first access)
- providers.web_searcher::WebSearcher, SearchServiceConfig, SearchServiceType (POS: Web search orchestrator)

[OUTPUT]
- Re-exports: WebSearcher, SearchServiceConfig, SearchServiceType, RestSearch, search_provider_chain

[POS]
Subpackage entry for search provider adapters and orchestration.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.web_search.providers.chain import search_provider_chain
    from myrm_agent_harness.toolkits.web_search.providers.rest_search import RestSearch
    from myrm_agent_harness.toolkits.web_search.providers.web_searcher import (
        SearchServiceConfig,
        SearchServiceType,
        WebSearcher,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "RestSearch": ("myrm_agent_harness.toolkits.web_search.providers.rest_search", "RestSearch"),
    "SearchServiceConfig": (
        "myrm_agent_harness.toolkits.web_search.providers.web_searcher",
        "SearchServiceConfig",
    ),
    "SearchServiceType": (
        "myrm_agent_harness.toolkits.web_search.providers.web_searcher",
        "SearchServiceType",
    ),
    "WebSearcher": ("myrm_agent_harness.toolkits.web_search.providers.web_searcher", "WebSearcher"),
    "search_provider_chain": (
        "myrm_agent_harness.toolkits.web_search.providers.chain",
        "search_provider_chain",
    ),
}

__all__ = [
    "RestSearch",
    "SearchServiceConfig",
    "SearchServiceType",
    "WebSearcher",
    "search_provider_chain",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
