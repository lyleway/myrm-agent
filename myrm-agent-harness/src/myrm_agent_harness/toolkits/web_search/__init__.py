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
and error hierarchy for unified import.
"""

from typing import TYPE_CHECKING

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
from .processing.search_results_processor import (
    combine_search_results_unified,
    search_results_to_documents,
)

if TYPE_CHECKING:
    from .engine import WebSearchTools
    from .providers.rest_search import RestSearch
    from .providers.web_searcher import SearchServiceConfig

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

_LAZY_SYMBOLS = {"RestSearch", "SearchServiceConfig", "WebSearchTools"}

if __debug__:
    _extra = _LAZY_SYMBOLS - set(__all__)
    if _extra:
        raise RuntimeError(f"web_search: lazy symbols not in __all__: {_extra}")


def __getattr__(name: str) -> object:
    """Lazy load RestSearch, SearchServiceConfig, and WebSearchTools on first access."""
    if name in _LAZY_SYMBOLS:
        if name == "RestSearch":
            from .providers.rest_search import RestSearch

            globals()[name] = RestSearch
            return RestSearch
        elif name == "SearchServiceConfig":
            from .providers.web_searcher import SearchServiceConfig

            globals()[name] = SearchServiceConfig
            return SearchServiceConfig
        elif name == "WebSearchTools":
            from .engine import WebSearchTools

            globals()[name] = WebSearchTools
            return WebSearchTools

    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
