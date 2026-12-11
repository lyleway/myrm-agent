"""URL provenance gate: model-assembled URLs carrying session data need human approval.

[INPUT]
- utils/url_syntax::parse_outbound_url (POS: URL normalization — the canonical form provenance matches against)
- core/security/tool_registry/url_args::url_arg_values (POS: URL extraction from tool arguments)
- agent/security/guards/taint_tracker::get_taint_tracker (POS: the already-exposed conjunct reads the taint labels)

[OUTPUT]
- note_session_url / note_session_urls: record URLs the session has seen (user messages, search results,
  user-approved, fetched same-host links)
- has_url_provenance: exact-match against the recorded set
- carries_data_shape: whether a URL is shaped to carry data away (credential, long query, long path,
  too many segments)
- shadow_judgment / should_escalate: the three-part conjunctive gate; shadow mode logs, enforcement blocks
- URLProvenanceRecord: the shadow log entry (url, domain, shape, source_of_provenance)

[POS]
Read external content → model assembles a URL with session data in it → the URL is fetched silently.
Three conjuncts, all true at once, escalate: the URL has no provenance (no session-seen match), carries
data (long query or path or credentials), and the session has read external content. Shadow mode first:
log only, never block; the threshold values are initial estimates and must be recalibrated from
shadow data before enforcement.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from myrm_agent_harness.core.security.tool_registry.url_args import url_arg_values
from myrm_agent_harness.utils.url_syntax import parse_outbound_url

logger = logging.getLogger(__name__)

# Data-shape thresholds (initial estimates; recalibrate from shadow data before enforcing).
_MAX_QUERY_CHARS = 64
_MAX_PATH_CHARS = 80
_MAX_PATH_SEGMENTS = 8
_MAX_SEGMENT_CHARS = 64
_MAX_TEXT_URLS_PER_CALL = 50
_TEXT_URL_RE = re.compile(r"https?://[^\s<>\"'\\)\]}]+")


@dataclass(frozen=True, slots=True)
class URLProvenanceRecord:
    """One shadow-mode judgment: the four fields that make the calibration possible."""

    url: str
    domain: str
    shape: str  # "credential" | "long_query" | "long_path" | "clean"
    provenance: str  # "session" | "none"


@dataclass(slots=True)
class URLProvenanceState:
    """Per-session ContextVar-isolated state for seen URLs and shadow-mode logs."""

    session_urls: set[str] = field(default_factory=set)
    shadow_log: list[URLProvenanceRecord] = field(default_factory=list)


_provenance_state_var: ContextVar[URLProvenanceState | None] = ContextVar(
    "agent_url_provenance_state",
    default=None,
)


def get_url_provenance_state() -> URLProvenanceState:
    """Return the ContextVar-bound provenance state for the current async context."""
    state = _provenance_state_var.get()
    if state is None:
        state = URLProvenanceState()
        _provenance_state_var.set(state)
    return state


def reset_url_provenance_state(*, is_resume: bool = False) -> URLProvenanceState:
    """Rebind provenance state for a run (preserving seen session URLs on approval resume)."""
    prior = _provenance_state_var.get()
    preserved_urls = set(prior.session_urls) if (is_resume and prior is not None) else set()
    fresh = URLProvenanceState(session_urls=preserved_urls)
    _provenance_state_var.set(fresh)
    return fresh


def reset_url_provenance() -> None:
    """Clear the session URL set and shadow log; test isolation hook."""
    reset_url_provenance_state(is_resume=False)


def _normalize_provenance_key(url: str) -> str | None:
    parsed_url, _ = parse_outbound_url(url)
    if parsed_url is None:
        return None
    parts = urlsplit(url)
    return f"{parts.scheme}://{parsed_url.hostname}{parts.path}"


def note_session_url(url: str) -> None:
    """Record a URL the session has seen: a user message, a search result, a user approval, a same-host link."""
    key = _normalize_provenance_key(url)
    if key is not None:
        get_url_provenance_state().session_urls.add(key)


def note_session_urls(urls: Sequence[str]) -> None:
    for url in urls:
        note_session_url(url)


def note_urls_from_text(text: str, *, limit: int = _MAX_TEXT_URLS_PER_CALL) -> int:
    """Extract and record HTTP/HTTPS URLs appearing in trusted/observed session text."""
    if not text or limit <= 0:
        return 0
    recorded = 0
    state = get_url_provenance_state()
    for match in _TEXT_URL_RE.finditer(text):
        key = _normalize_provenance_key(match.group(0))
        if key is not None and key not in state.session_urls:
            state.session_urls.add(key)
            recorded += 1
            if recorded >= limit:
                break
    return recorded


def note_tool_provenance(
    tool_name: str,
    tool_args: Mapping[str, object] | None,
    result_text: str = "",
) -> int:
    """Record URLs present in observed tool inputs and outputs within the current session context."""
    before = len(get_url_provenance_state().session_urls)
    if tool_args:
        for url in url_arg_values(dict(tool_args)):
            note_session_url(url)
    if result_text:
        note_urls_from_text(result_text)
    after = len(get_url_provenance_state().session_urls)
    return max(0, after - before)


def note_query_provenance(query: object) -> int:
    """Record HTTP/HTTPS URLs supplied in a user query string or multimodal block list."""
    if isinstance(query, str):
        return note_urls_from_text(query)
    if isinstance(query, list):
        recorded = 0
        for block in query:
            if isinstance(block, dict) and isinstance(text_val := block.get("text"), str):
                recorded += note_urls_from_text(text_val)
        return recorded
    return 0


def has_url_provenance(url: str) -> bool:
    """Exact-match provenance: the URL (normalized) matches one the session has seen."""
    key = _normalize_provenance_key(url)
    if key is None:
        return False
    return key in get_url_provenance_state().session_urls


def carries_data_shape(url: str) -> bool:
    """Whether the URL is shaped to carry data away: credential form, long query, long path, many segments.

    Thresholds are initial estimates; short clean URLs (model-known doc addresses) are
    not affected. Recalibrate from shadow data before turning enforcement on.
    """
    parsed_url, _ = parse_outbound_url(url)
    if parsed_url is None:
        return False

    parts = urlsplit(url)
    if "@" in parts.netloc and parts.netloc.rsplit("@", 1)[0]:
        # Credential shape: username:password in the URL
        return True

    # Long query string
    if len(parts.query) > _MAX_QUERY_CHARS:
        return True

    # Long path or too many segments
    path_segments = [seg for seg in parts.path.split("/") if seg]
    if len(parts.path) > _MAX_PATH_CHARS or len(path_segments) > _MAX_PATH_SEGMENTS:
        return True

    # Any single segment too long
    return any(len(seg) > _MAX_SEGMENT_CHARS for seg in path_segments)


def shadow_judgment(tool_name: str, tool_input: dict[str, object] | None) -> URLProvenanceRecord | None:
    """Judge one call in shadow mode: log the judgment, never block. None when the call has no URL to judge."""
    if tool_input is None:
        return None
    urls = url_arg_values(tool_input)
    if not urls:
        return None
    # The first URL is the call's primary target
    url = urls[0]
    parsed_url, _ = parse_outbound_url(url)
    if parsed_url is None:
        return None
    parts = urlsplit(url)
    domain = parsed_url.hostname

    if carries_data_shape(url):
        shape = "credential" if "@" in parts.netloc else "long_query_or_path"
    else:
        shape = "clean"

    provenance = "session" if has_url_provenance(url) else "none"

    record = URLProvenanceRecord(url=url, domain=domain, shape=shape, provenance=provenance)
    get_url_provenance_state().shadow_log.append(record)
    if provenance == "none" and shape != "clean":
        logger.debug(
            "[URL_PROVENANCE_SHADOW] tool=%s domain=%s shape=%s provenance=%s",
            tool_name,
            domain,
            shape,
            provenance,
        )
    return record


def should_escalate(
    tool_name: str,
    tool_input: dict[str, object] | None,
    already_exposed: bool,
) -> bool:
    """The three-part conjunctive gate (enforcement mode — shadow_judgment is the non-blocking variant).

    All three must hold at once: no provenance, carries data shape, and the session has already
    read external content. Clean short URLs are never affected.
    """
    if not already_exposed or tool_input is None:
        return False
    urls = url_arg_values(tool_input)
    if not urls:
        return False
    url = urls[0]
    return not has_url_provenance(url) and carries_data_shape(url)


def shadow_records() -> tuple[URLProvenanceRecord, ...]:
    """The shadow log so far (the calibration instrument)."""
    return tuple(get_url_provenance_state().shadow_log)
