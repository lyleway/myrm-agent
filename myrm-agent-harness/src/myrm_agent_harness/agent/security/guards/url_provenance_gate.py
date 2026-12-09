"""URL provenance gate: model-assembled URLs carrying session data need human approval (R8).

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
log only, never block; the threshold values start from Telegram's Dictator and must be recalibrated from
shadow data before enforcement.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from myrm_agent_harness.core.security.tool_registry.url_args import url_arg_values
from urllib.parse import urlsplit

from myrm_agent_harness.utils.url_syntax import parse_outbound_url

logger = logging.getLogger(__name__)

# Session-scoped set of normalized URLs the session has legitimately seen.
_session_urls: set[str] = set()

# Shadow-mode log: every judgment with its four fields (R8's measurement instrument).
_shadow_log: list[URLProvenanceRecord] = []

# Data-shape thresholds (Dictator's initial values; recalibrate from shadow data before enforcing).
_MAX_QUERY_CHARS = 64
_MAX_PATH_CHARS = 80
_MAX_PATH_SEGMENTS = 8
_MAX_SEGMENT_CHARS = 64


@dataclass(frozen=True, slots=True)
class URLProvenanceRecord:
    """One shadow-mode judgment: the four fields that make the calibration possible."""

    url: str
    domain: str
    shape: str  # "credential" | "long_query" | "long_path" | "clean"
    provenance: str  # "session" | "none"


def reset_url_provenance() -> None:
    """Clear the session URL set and shadow log; test isolation hook."""
    _session_urls.clear()
    _shadow_log.clear()


def note_session_url(url: str) -> None:
    """Record a URL the session has seen: a user message, a search result, a user approval, a same-host link."""
    parsed_url, _ = parse_outbound_url(url)
    if parsed_url is not None:
        parts = urlsplit(url)
        _session_urls.add(f"{parts.scheme}://{parsed_url.hostname}{parts.path}")


def note_session_urls(urls: list[str]) -> None:
    for url in urls:
        note_session_url(url)


def has_url_provenance(url: str) -> bool:
    """Exact-match provenance: the URL (normalized) matches one the session has seen."""
    parsed_url, _ = parse_outbound_url(url)
    if parsed_url is None:
        return False
    parts = urlsplit(url)
    key = f"{parts.scheme}://{parsed_url.hostname}{parts.path}"
    return key in _session_urls


def carries_data_shape(url: str) -> bool:
    """Whether the URL is shaped to carry data away: credential form, long query, long path, many segments.

    Dictator's thresholds are the starting point; short clean URLs (model-known doc addresses) are
    not affected. Recalibrate from shadow data before turning enforcement on.
    """
    parsed_url, _ = parse_outbound_url(url)
    if parsed_url is None:
        return False

    parts = urlsplit(url)
    canonical = parts.netloc.rsplit("@", 1)[-1]  # strip credential portion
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
    if any(len(seg) > _MAX_SEGMENT_CHARS for seg in path_segments):
        return True

    return False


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
    _shadow_log.append(record)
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
    return tuple(_shadow_log)