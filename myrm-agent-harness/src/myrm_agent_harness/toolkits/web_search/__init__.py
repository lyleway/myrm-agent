"""Web search toolkit.


[INPUT]
- core.common::SearchResult, Citation (POS: search result and citation data models)
- core.exceptions::AllQueriesFailedError, SearchAPIError, etc. (POS: web search error hierarchy)
- core.error_handling::is_config_or_auth_failure (POS: search failure classification)
- processing.search_results_processor::combine_search_results_unified, search_results_to_documents (POS: result processing utilities)

[OUTPUT]
- SearchResult, Citation, WebSearchTools, RestSearch, SearchServiceConfig: core search types and tools
- Error types: AllQueriesFailedError, SearchAPIError, SearchConfigError, WebSearchError, ErrorContext, SearchFailureKind
- is_config_or_auth_failure: whether a search failed for a reason only the owner of its configuration can fix
- combine_search_results_unified, search_results_to_documents: result processors

[POS]
Web search toolkit entry point. Aggregates and re-exports search tools, result types,
and error hierarchy for unified import. Names resolve on first access so importing the
package does not load provider clients or document models.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .core.common import Citation, SearchResult
    from .core.error_handling import is_config_or_auth_failure
    from .core.exceptions import (
        AllQueriesFailedError,
        ErrorContext,
        SearchAPIError,
        SearchConfigError,
        SearchFailureKind,
        WebSearchError,
    )
    from .engine import WebSearchTools
    from .processing.search_results_processor import (
        combine_search_results_unified,
        search_results_to_documents,
    )
    from .providers.rest_search import RestSearch
    from .providers.web_searcher import SearchServiceConfig

_EXPORTS: dict[str, tuple[str, str]] = {
    "AllQueriesFailedError": (".core.exceptions", "AllQueriesFailedError"),
    "Citation": (".core.common", "Citation"),
    "ErrorContext": (".core.exceptions", "ErrorContext"),
    "RestSearch": (".providers.rest_search", "RestSearch"),
    "SearchAPIError": (".core.exceptions", "SearchAPIError"),
    "SearchConfigError": (".core.exceptions", "SearchConfigError"),
    "SearchFailureKind": (".core.exceptions", "SearchFailureKind"),
    "SearchResult": (".core.common", "SearchResult"),
    "SearchServiceConfig": (".providers.web_searcher", "SearchServiceConfig"),
    "WebSearchError": (".core.exceptions", "WebSearchError"),
    "WebSearchTools": (".engine", "WebSearchTools"),
    "combine_search_results_unified": (
        ".processing.search_results_processor",
        "combine_search_results_unified",
    ),
    "is_config_or_auth_failure": (".core.error_handling", "is_config_or_auth_failure"),
    "search_results_to_documents": (".processing.search_results_processor", "search_results_to_documents"),
}

__all__ = [
    "AllQueriesFailedError",
    "Citation",
    "ErrorContext",
    "RestSearch",
    "SearchAPIError",
    "SearchConfigError",
    "SearchFailureKind",
    "SearchResult",
    "SearchServiceConfig",
    "WebSearchError",
    "WebSearchTools",
    "combine_search_results_unified",
    "is_config_or_auth_failure",
    "search_results_to_documents",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
