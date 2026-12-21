"""The tool errors no retry can fix, and their registration for the circuit breaker.

[INPUT]
- agent.middlewares._session_context::get_terminal_errors (POS: Middleware session context; the run's registry of errors no retry can fix)
- toolkits.browser.exceptions::BrowserLaunchError (POS: Browser tool exceptions)
- toolkits.web_search.core.error_handling::is_config_or_auth_failure (POS: Search error classification; tells a search failure only the owner of its configuration can fix)
- utils.errors::ToolError, ToolErrorCategory (POS: Framework-level error handling. Defines ToolError (implementing format_for_llm protocol) and ModelOutputValidator for structured error reporting.)

[OUTPUT]
- TERMINAL_CONFIG_OR_AUTH: category prefix of a configuration or credential failure, scoped by tool family
- classify_terminal_error(): the family-scoped category of a typed configuration, credential or launch failure, else None
- is_search_config_or_auth_error(): whether an error is a search failure only the owner of the search configuration can fix
- register_config_or_auth_error(): files the category of a typed configuration, credential or launch failure in the run's registry
- register_terminal_error(): also files the sandbox category a ToolError declares

[POS]
A tool exception is catalogued where it is first caught. The executor's retry loop and the interceptor's error
handler call ``register_terminal_error``. The replan middleware, which in the default chain answers the failed call
before either of them sees the exception, calls ``register_config_or_auth_error``: a typed failure is the tool's own
statement that its configuration is broken, while a sandbox category is read from command output, so filing it there
would refuse the web, browser or write tools for the rest of the run after a refused local connection or a read-only
``.git``. The circuit breaker refuses the calls that depend on a filed category.
"""

from __future__ import annotations

from myrm_agent_harness.agent.middlewares._session_context import get_terminal_errors
from myrm_agent_harness.toolkits.browser.exceptions import BrowserLaunchError
from myrm_agent_harness.toolkits.web_search.core.error_handling import is_config_or_auth_failure
from myrm_agent_harness.utils.errors import ToolError, ToolErrorCategory
from myrm_agent_harness.utils.logger_utils import get_agent_logger

logger = get_agent_logger(__name__)

# A configuration or credential failure is scoped per tool family, so a broken search configuration does not disable
# the browser tools (independent infrastructure) and the other way round.
TERMINAL_CONFIG_OR_AUTH = ToolErrorCategory.CONFIG_OR_AUTH.value
_CONFIG_OR_AUTH_FAMILY_SEARCH = f"{TERMINAL_CONFIG_OR_AUTH}:search"
_CONFIG_OR_AUTH_FAMILY_BROWSER = f"{TERMINAL_CONFIG_OR_AUTH}:browser"

# The categories a ToolError declares when the sandbox itself is the problem: the rest of the run cannot reach the
# network or write outside /workspace, whatever another call tries.
_DECLARED_TERMINAL_CATEGORIES = frozenset({ToolErrorCategory.NETWORK_BLOCKED, ToolErrorCategory.SANDBOX_RO})


def classify_terminal_error(e: Exception) -> str | None:
    """Classify an exception as a non-recoverable terminal error.

    Returns the terminal error category (e.g. ``"config_or_auth:search"``) when the error is a configuration or
    authentication failure that no amount of parameter variation can fix, otherwise ``None``.

    These errors are structurally distinct from retryable failures:
    - ``SearchConfigError`` — missing/invalid provider configuration: no API key, or a key the provider turned away.
    - A search failure whose context is of the configuration-or-authentication kind (or, with no kind declared,
      records HTTP 401/403) — the provider rejects the credentials, or none was set. The failure is a provider's
      ``SearchAPIError``, or the ``AllQueriesFailedError`` a chain or a batch of queries ends with, which carries the
      context that decided it.
    - ``BrowserLaunchError`` — browser environment is broken and cannot be fixed by retrying.

    The returned category is scoped to the tool family (``:search`` / ``:browser``) so the circuit breaker only blocks
    tools of the same family, never unrelated network tooling.
    """
    if is_config_or_auth_failure(e):
        return _CONFIG_OR_AUTH_FAMILY_SEARCH

    if isinstance(e, BrowserLaunchError):
        return _CONFIG_OR_AUTH_FAMILY_BROWSER

    return None


def is_search_config_or_auth_error(error: Exception) -> bool:
    """Whether ``error`` is a search failure that only the owner of the search configuration can fix.

    A key the provider turned away, a missing key or endpoint: a retry, another query or another model changes nothing,
    so a step that ends this way is attributed to the configuration and not to the search tool.
    """
    return classify_terminal_error(error) == _CONFIG_OR_AUTH_FAMILY_SEARCH


def _declared_terminal_category(error: Exception) -> str | None:
    """The sandbox category a ``ToolError`` declares, as its plain value; ``None`` for any other error."""
    declared = error.error_category if isinstance(error, ToolError) else None
    return ToolErrorCategory(declared).value if declared in _DECLARED_TERMINAL_CATEGORIES else None


def _file(category: str | None, error: Exception, tool_name: str) -> str | None:
    if category is None:
        return None

    get_terminal_errors().add(category)
    logger.warning(
        "Registered terminal error '%s' after [%s] %s — subsequent %s-class calls are circuit-broken this turn",
        category,
        tool_name,
        type(error).__name__,
        category,
    )
    return category


def register_config_or_auth_error(error: Exception, tool_name: str) -> str | None:
    """File the family category of a typed configuration, credential or launch failure; ``None`` for any other error."""
    return _file(classify_terminal_error(error), error, tool_name)


def register_terminal_error(error: Exception, tool_name: str) -> str | None:
    """File the terminal category of ``error`` in the run's registry; ``None`` when no retry-proof category applies.

    A ``ToolError`` that declares ``network_blocked`` or ``sandbox_ro`` registers that category; a typed failure
    registers its family's category (``classify_terminal_error``). Anything else leaves the registry as it is: the same
    call or another one may still succeed.
    """
    return _file(_declared_terminal_category(error) or classify_terminal_error(error), error, tool_name)


__all__ = [
    "TERMINAL_CONFIG_OR_AUTH",
    "classify_terminal_error",
    "is_search_config_or_auth_error",
    "register_config_or_auth_error",
    "register_terminal_error",
]
