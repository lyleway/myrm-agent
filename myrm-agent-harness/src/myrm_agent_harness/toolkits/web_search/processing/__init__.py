"""Search result processing, query constraint mapping, and citation resolution.

[INPUT]
- processing._explicit_params (POS: Agent explicit search constraints mapped onto provider parameters)
- processing.identifier_pinning (POS: Exact-phrase pinning of CVE ids and DOIs)
- processing.search_results_processor (POS: Search result post-processor)

[OUTPUT]
- Re-exports: combine_search_results_unified, search_results_to_documents, apply_domain_diversity_sort, describe_time_range_caveats, resolve_site_operators, resolve_time_range, split_site_operators, pin_structured_identifiers

[POS]
Subpackage entry for search post-processing and query constraint mapping.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.web_search.processing._explicit_params import (
        describe_time_range_caveats,
        resolve_site_operators,
        resolve_time_range,
        split_site_operators,
    )
    from myrm_agent_harness.toolkits.web_search.processing.identifier_pinning import pin_structured_identifiers
    from myrm_agent_harness.toolkits.web_search.processing.search_results_processor import (
        apply_domain_diversity_sort,
        combine_search_results_unified,
        search_results_to_documents,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "apply_domain_diversity_sort": ("myrm_agent_harness.toolkits.web_search.processing.search_results_processor", "apply_domain_diversity_sort"),
    "combine_search_results_unified": ("myrm_agent_harness.toolkits.web_search.processing.search_results_processor", "combine_search_results_unified"),
    "describe_time_range_caveats": ("myrm_agent_harness.toolkits.web_search.processing._explicit_params", "describe_time_range_caveats"),
    "pin_structured_identifiers": ("myrm_agent_harness.toolkits.web_search.processing.identifier_pinning", "pin_structured_identifiers"),
    "resolve_site_operators": ("myrm_agent_harness.toolkits.web_search.processing._explicit_params", "resolve_site_operators"),
    "resolve_time_range": ("myrm_agent_harness.toolkits.web_search.processing._explicit_params", "resolve_time_range"),
    "search_results_to_documents": ("myrm_agent_harness.toolkits.web_search.processing.search_results_processor", "search_results_to_documents"),
    "split_site_operators": ("myrm_agent_harness.toolkits.web_search.processing._explicit_params", "split_site_operators"),
}

__all__ = [
    "apply_domain_diversity_sort",
    "combine_search_results_unified",
    "describe_time_range_caveats",
    "pin_structured_identifiers",
    "resolve_site_operators",
    "resolve_time_range",
    "search_results_to_documents",
    "split_site_operators",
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
