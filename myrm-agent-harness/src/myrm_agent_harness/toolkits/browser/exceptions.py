"""Browser toolkit exception hierarchy.

Provides fine-grained exception types for browser operations with clear
semantic meaning and exception chaining support.

Architecture:
    BrowserError (root)
    ├── BrowserPoolError
    │   ├── BrowserLaunchError
    │   │   └── EngineUnavailableError
    │   └── BrowserPoolClosedError
    ├── BrowserSessionError
    │   └── BrowserNavigationError
    ├── BrowserToolError
    │   ├── ClickTargetUnreachableError
    │   ├── RefNotFoundError
    │   └── RefBlockedError
    └── AriaError
        └── AriaAcquisitionError

Usage:
    try:
        await pool.acquire_page()
    except BrowserLaunchError as e:
        logger.error(f"Failed to launch browser: {e}")


[INPUT]
- urllib.parse::urlparse (POS: URL parsing and normalization)
- core.security.redact::redact_closed_text, redact_for_llm, redact_sensitive_text (POS: public facade of the redaction domain)
- utils.navigation_recovery::navigation_recovery_suggestions (POS: maps the HTTP status and Chromium error text of a failed navigation to the Agent's recovery steps)

[OUTPUT]
- BrowserError: Root exception for all browser operations
- BrowserPoolError: Pool management errors
- BrowserLaunchError: Browser launch failures
- EngineUnavailableError: Requested engine refused before any session state changed
- BrowserPoolClosedError: Work asked of a pool that was shut down
- BrowserSessionError: Session operation errors
- BrowserNavigationError: Navigation failure with the url, status and error text and the recovery steps for them
- BrowserToolError: Tool execution errors
- RefNotFoundError: ref failure exception (structured diagnosis + URL change classification + smart suggestion generation + context refs sampling)
- RefBlockedError: the ref names an element an open dialog or overlay covers
- AriaError: ARIA snapshot errors (AriaAcquisitionError: the page or region produced no snapshot)

[POS]
Exception hierarchy definition. RefNotFoundError provides structured diagnostic info, including URL change classification (path/query/hash/none), smart recovery suggestions, and context refs sampling to help Agents quickly locate issues and recover.
"""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlparse

from myrm_agent_harness.core.security.redact import (
    redact_closed_text,
    redact_for_llm,
    redact_sensitive_text,
)
from myrm_agent_harness.toolkits.browser.utils.navigation_recovery import navigation_recovery_suggestions


class BrowserError(Exception):
    """Root exception for all browser toolkit operations (enhanced with diagnostics).

    All browser-related exceptions inherit from this base class, allowing
    broad exception handling when needed while maintaining fine-grained
    exception types for specific error cases.

    Enhanced features:
    - Diagnostic information for root cause analysis
    - Recovery suggestions prioritized by success probability
    - Error classification for metrics and alerting
    """

    def __init__(
        self,
        message: str,
        *,
        context: dict[str, object] | None = None,
        cause: Exception | None = None,
        diagnostic_info: dict[str, object] | None = None,
        recovery_suggestions: list[str] | None = None,
        error_code: str | None = None,
    ) -> None:
        """Initialize browser error with message and optional context.

        Args:
            message: Human-readable error description (credentials are redacted)
            context: Optional context data (URL, timeout, etc.)
            cause: Optional underlying exception
            diagnostic_info: Diagnostic information for debugging
            recovery_suggestions: Prioritized list of recovery actions
            error_code: Error classification code
        """
        # Redact at construction: tool errors reach the LLM as str(e) via
        # LangGraph's default tool-error propagation, so the message itself is the
        # last line of defense against credential leakage (OAuth codes, API keys). A message that stops inside a
        # private key leaves it closed, so the lines ``format_for_llm`` puts behind it are not masked with the key
        # by the pass that follows.
        message = redact_closed_text(message)
        super().__init__(message)
        self.message = message
        self.context = context or {}
        self.__cause__ = cause
        self.diagnostic_info = diagnostic_info or {}
        self.recovery_suggestions = recovery_suggestions or []
        self.error_code = error_code

    def format_for_llm(self) -> str:
        """Format error for LLM consumption with full diagnostic context.

        Credentials embedded in the message or context (OAuth codes in URLs,
        API keys, token fragments) are redacted before the text reaches the LLM.
        """
        parts = [f"Error: {redact_closed_text(self.message)}"]

        if self.error_code:
            parts.append(f"Error Code: {self.error_code}")

        if self.context:
            parts.append("\nContext:")
            for key, value in self.context.items():
                parts.append(f"  - {key}: {redact_for_llm(value)}")

        if self.diagnostic_info:
            parts.append("\nDiagnostic Info:")
            for key, value in self.diagnostic_info.items():
                parts.append(f"  - {key}: {redact_for_llm(value)}")

        if self.recovery_suggestions:
            parts.append("\nRecovery Suggestions:")
            for i, suggestion in enumerate(self.recovery_suggestions, 1):
                parts.append(f"  {i}. {redact_closed_text(suggestion)}")

        return "\n".join(parts)


class BrowserPoolError(BrowserError):
    """Errors related to browser pool management.

    Raised when browser instance lifecycle operations fail, including
    browser launch.
    """


class BrowserLaunchError(BrowserPoolError):
    """Failed to launch browser instance.

    Raised when Playwright/Patchright fails to launch a browser process,
    typically due to missing binaries, insufficient resources, or
    conflicting processes.
    """


class EngineUnavailableError(BrowserLaunchError):
    """Requested browser engine cannot be used; nothing was launched or closed.

    Raised by pre-flight checks (the optional engine is not installed, or the active
    browser is an attached real browser that cannot be swapped), so unlike a plain
    ``BrowserLaunchError`` the session is guaranteed untouched.
    """


class BrowserPoolClosedError(BrowserPoolError):
    """The pool was shut down, so it launches no browser and hands out no page.

    A caller that still holds the pool after shutdown (a session that outlived it) gets this error instead of
    bringing the browsers back after the application closed them.
    """


class BrowserSessionError(BrowserError):
    """Errors related to browser session operations.

    Raised when page-level operations fail, including navigation,
    network errors, and timeouts.
    """


class BrowserNavigationError(BrowserSessionError):
    """Failed to navigate to URL (with intelligent diagnostics).

    Raised when page.goto() or related navigation methods fail,
    typically due to invalid URLs, DNS errors, or server errors.

    Auto-generates recovery suggestions based on error type and status code.
    """

    def __init__(
        self,
        message: str,
        *,
        url: str | None = None,
        status_code: int | None = None,
        error_text: str | None = None,
        context: dict[str, object] | None = None,
        cause: Exception | None = None,
    ) -> None:
        """Initialize navigation error with intelligent diagnostics.

        Args:
            message: Error description
            url: URL that failed to load
            status_code: HTTP status code (if available)
            error_text: Browser error message
            context: Additional context
            cause: Underlying exception
        """
        diagnostic_info: dict[str, object] = {}
        if url:
            diagnostic_info["url"] = url
        if status_code:
            diagnostic_info["status_code"] = status_code
        if error_text:
            diagnostic_info["error_text"] = error_text

        recovery_suggestions = navigation_recovery_suggestions(status_code, error_text)
        error_code = f"BROWSER_NAV_{status_code}" if status_code else "BROWSER_NAV_FAILED"

        super().__init__(
            message,
            context=context,
            cause=cause,
            diagnostic_info=diagnostic_info,
            recovery_suggestions=recovery_suggestions,
            error_code=error_code,
        )


class BrowserToolError(BrowserError):
    """Errors related to browser tool execution.

    Raised when browser tools (navigation, interaction, etc.) fail to
    execute their low-level operations (e.g. unreachable click target,
    stale element reference).
    """


class ClickTargetUnreachableError(BrowserToolError):
    """An interaction target cannot be brought into the viewport at all.

    Raised when humanized pre-scrolling failed and the target has no
    wheel-scrollable ancestor (e.g. a locked-scroll page with body overflow
    hidden), so even the native scrollIntoViewIfNeeded fallback would clamp the
    pointer to the viewport edge and silently miss. Prefer a loud error over a
    click that reports success while hitting nothing.
    """


class AriaError(BrowserError):
    """Errors related to ARIA snapshot operations.

    Raised when ARIA tree acquisition, parsing, or rendering fails.
    """


class AriaAcquisitionError(AriaError):
    """Failed to acquire the ARIA tree of the page or of a region of it.

    Raised when the browser produces no snapshot, typically because the selector matches no element
    (or several), or the page does not answer in time.
    """


class RefBlockedError(BrowserToolError):
    """The ref names an element an open dialog or overlay covers: acting on it would not reach it.

    Raised at once instead of letting the click wait out its actionability timeout.
    """

    def __init__(self, ref: str, role: str, name: str) -> None:
        self.ref = ref
        super().__init__(
            f'Ref {ref} ({role} "{name}") is blocked: an open dialog or overlay covers it. '
            "Act inside that dialog first (close it or answer it), then call browser_snapshot(diff=False) "
            "to continue."
        )


class RefNotFoundError(BrowserToolError):
    """The element a ref names is no longer in the page: removed, replaced or left behind by a navigation.

    Provides structured context to help LLM agents diagnose and recover by
    including sample refs and actionable suggestions with URL change detection.

    Attributes:
        ref: The ref whose element is gone
        total_refs: How many refs the snapshots of the tab handed out
        ref_range: First and last of them
        context_refs: A sample of them with role and label
        last_snapshot_url: URL when last snapshot was taken (for change detection)
    """

    def __init__(
        self,
        ref: str,
        total_refs: int,
        ref_range: str,
        context_refs: list[dict[str, str]],
        *,
        last_snapshot_url: str | None = None,
        context: dict[str, object] | None = None,
    ) -> None:
        """Initialize RefNotFoundError with structured context and intelligent suggestions.

        Args:
            ref: The requested ref that was not found
            total_refs: Total count of available refs
            ref_range: Range of ref IDs (e.g., "e3-e48")
            context_refs: Sample refs with role/name for LLM diagnosis
            last_snapshot_url: URL when last snapshot was taken (enables smart suggestions)
            context: Additional context (action, text, page_url, etc.)
        """
        self.ref = ref
        self.total_refs = total_refs
        self.ref_range = ref_range
        self.context_refs = context_refs
        self.last_snapshot_url = last_snapshot_url

        context_info = (
            "\n".join(f'  - {r["ref"]}: {r["role"]} "{r["name"]}"' for r in context_refs[:5])
            if context_refs
            else "  (none)"
        )

        page_url = context.get("page_url") if context else None
        current_url = page_url if isinstance(page_url, str) else None
        suggestion = self._generate_suggestion(current_url, last_snapshot_url)

        message = (
            f"Ref not found: {ref}\n"
            f"Available refs: {self.total_refs} refs ({ref_range})\n"
            f"Context refs:\n{context_info}\n"
            f"{suggestion}"
        )

        super().__init__(message, context=context)

    @staticmethod
    def _classify_url_change(
        last_url: str, current_url: str
    ) -> tuple[Literal["path", "query", "hash", "none"], str, str]:
        """Classify URL change type with normalization.

        Args:
            last_url: Last snapshot URL
            current_url: Current page URL

        Returns:
            (change_type, last_normalized, current_normalized)
            change_type: "path" (navigation) | "query" (params) | "hash" (anchor) | "none" (unchanged)
        """
        if last_url == current_url:
            return ("none", last_url, current_url)

        last = urlparse(last_url)
        curr = urlparse(current_url)

        last_base = f"{last.scheme.lower()}://{last.netloc.lower()}{last.path.rstrip('/') or '/'}"
        curr_base = f"{curr.scheme.lower()}://{curr.netloc.lower()}{curr.path.rstrip('/') or '/'}"

        if last_base != curr_base:
            return ("path", last_base, curr_base)

        if last.query != curr.query:
            last_full = f"{last_base}?{last.query}" if last.query else last_base
            curr_full = f"{curr_base}?{curr.query}" if curr.query else curr_base
            return ("query", last_full, curr_full)

        if last.fragment != curr.fragment:
            return ("hash", last_url, current_url)

        return ("none", last_url, current_url)

    @staticmethod
    def _generate_suggestion(current_url: str | None, last_snapshot_url: str | None) -> str:
        """Generate intelligent suggestion based on URL change detection.

        Args:
            current_url: Current page URL
            last_snapshot_url: URL when last snapshot was taken

        Returns:
            Actionable suggestion message
        """
        if not current_url or not last_snapshot_url:
            return (
                "Suggestion: Page structure may have changed. "
                "Call browser_snapshot(diff=False) to get fresh refs, then retry the interaction."
            )

        change_type, last_norm, curr_norm = RefNotFoundError._classify_url_change(last_snapshot_url, current_url)
        # Redact before surfacing URLs to the LLM: query-string credentials (OAuth
        # code, signed params) must not leak through the tool error message.
        last_norm = redact_sensitive_text(last_norm)
        curr_norm = redact_sensitive_text(curr_norm)

        messages = {
            "path": (
                f"Page has navigated from {last_norm} to {curr_norm}. "
                "Call browser_snapshot(diff=False) to get new page refs, then retry the interaction."
            ),
            "query": (
                f"Query params changed ({last_norm} → {curr_norm}). "
                "Call browser_snapshot(diff=False) to refresh dynamic content refs, then retry the interaction."
            ),
            "hash": (
                f"Page scrolled to anchor ({last_norm} → {curr_norm}). "
                "Call browser_snapshot(diff=False) if refs changed, then retry the interaction."
            ),
        }
        return messages.get(
            change_type,
            (
                "Page URL unchanged but ref not found. Possible causes: "
                "dynamic content loaded, element removed, or page structure changed. "
                "Call browser_snapshot(diff=False) to get fresh refs, then retry the interaction."
            ),
        )
