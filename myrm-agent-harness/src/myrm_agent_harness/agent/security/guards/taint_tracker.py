"""Taint Tracker — session-level information-flow tracking for tool outputs.

Tracks which tool categories have produced output in the current session,
and checks whether a tool call is safe given the accumulated taint labels.

Since the LLM is a black box, taint propagation is approximate: once a
tool produces tainted output, all subsequent tool calls to incompatible
sinks are escalated to ASK (require user approval) rather than blocked.

[INPUT]
- agent.security.command_rules::command_text (POS: the text a command-bearing tool runs: the one field of its input the tool executes)
- core.context_vars::approval_session_var (POS: the approval session key a run was opened under, the key its credential taints are kept by)
- core.security.domain_match::host_matches (POS: one reading of the domain entries of a network list)
- core.security.tool_registry::URL_BEARING_PERMISSIONS, resolve_permission_type, url_arg_hosts (POS: the tools that take URLs, the permission type of a call, and the hosts of the URLs a call names under every argument spelling)

[OUTPUT]
- TaintLabel: source categories (EXTERNAL_NETWORK, SECRET, PII_SENSITIVE, UNTRUSTED_INGRESS)
- TaintTracker: one run's taint accumulator; credential-class labels are also written to the session's store
- TAINT_SINK_POLICIES: sink tool name (a tool, never a permission type) → set of blocked TaintLabels
- get_taint_tracker() / reset_taint_tracker(): the run's tracker (ContextVar) and the start of a run's taint state
- reset_taint_session() / clear_all_taint_sessions_for_tests(): the end of one session's credential taints; test isolation for the whole store

[POS]
Layer 2 enhancement. Sits between tool_interceptor (records taint after
tool execution) and tool_approval (checks taint before tool execution).
Prevents the classic prompt-injection → command-injection attack chain
by escalating suspicious tool calls to user approval.

A credential-class label outlives its run in a bounded process-level store keyed by the approval session: the
server runs every turn (an approval resume too) as its own asyncio task, and a ContextVar dies with the turn.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Collection
from contextvars import ContextVar
from enum import StrEnum, unique

from myrm_agent_harness.agent.security.command_rules import command_text
from myrm_agent_harness.core.context_vars import approval_session_var
from myrm_agent_harness.core.security.domain_match import host_matches
from myrm_agent_harness.core.security.tool_registry import (
    URL_BEARING_PERMISSIONS,
    resolve_permission_type,
    url_arg_hosts,
)

logger = logging.getLogger(__name__)


@unique
class TaintLabel(StrEnum):
    """Categories of tainted data flowing through the session."""

    EXTERNAL_NETWORK = "external_network"
    SECRET = "secret"
    PII_SENSITIVE = "pii_sensitive"
    UNTRUSTED_INGRESS = "untrusted_ingress"


TAINT_SINK_POLICIES: dict[str, frozenset[TaintLabel]] = {
    "bash_code_execute_tool": frozenset({TaintLabel.EXTERNAL_NETWORK, TaintLabel.UNTRUSTED_INGRESS}),
    "file_write_tool": frozenset({TaintLabel.EXTERNAL_NETWORK, TaintLabel.UNTRUSTED_INGRESS}),
    "file_edit_tool": frozenset({TaintLabel.EXTERNAL_NETWORK, TaintLabel.UNTRUSTED_INGRESS}),
    "web_fetch_tool": frozenset({TaintLabel.SECRET}),
    "browser_navigate_tool": frozenset({TaintLabel.SECRET}),
    "browser_snapshot_tool": frozenset({TaintLabel.SECRET}),
    "browser_extract_tool": frozenset({TaintLabel.SECRET}),
}

_BASH_EGRESS_RE = re.compile(
    r"(?:\bcurl\b|\bwget\b|\bnc\b|\bncat\b|\bsocat\b|\bssh\b|\bscp\b|\brsync\b|\bftp\b)[\s\S]{1,60}https?://|"
    r"(?:\bcurl\b|\bwget\b|\bnc\b|\bncat\b|\bsocat\b)\s+-[A-Za-z0-9]*[dF]",
    re.IGNORECASE,
)

# A credential-class label outlives the run that recorded it: the model may still remember what it read, so the
# label stays for the session. EXTERNAL_NETWORK and UNTRUSTED_INGRESS stay per run: keeping them for the session
# would add approvals to coding sessions after one web use, and that rate has not been measured.
_PERSISTED_LABELS = frozenset({TaintLabel.SECRET, TaintLabel.PII_SENSITIVE})


class TaintTracker:
    """Accumulates the taint labels and their sources of one Agent run.

    Once a label is added it stays for the run, and a credential-class label also stays for the session: it is
    written to the session's store, so every later attended run of that session starts with it. An unattended run
    (``persist_session=False``) neither reads nor writes that store. This is conservative by design — we cannot know
    whether the LLM has "forgotten" the tainted data from its context.
    """

    __slots__ = ("_session_key", "_taints")

    def __init__(self, session_key: str | None = None) -> None:
        # The session the credential-class labels are kept under ("" = the context's own store, for a run that
        # carries no session key); None keeps every label with this tracker alone.
        self._session_key = session_key
        # Maps TaintLabel to a set of sources (e.g., URLs, file paths)
        self._taints: dict[TaintLabel, set[str]] = {}

    def record(self, label: TaintLabel, source: str | None = None) -> None:
        """Record that tainted data of the given type is now in the LLM context.

        Args:
            label: The category of taint.
            source: Optional specific source of the taint (e.g., a URL).
        """
        if label not in self._taints:
            self._taints[label] = set()
            logger.warning("[TAINT] Recorded new label: %s", label)

        if source and source not in self._taints[label]:
            self._taints[label].add(source)
            logger.info("[TAINT] Added source '%s' to label %s", source, label)

        if self._session_key is not None and label in _PERSISTED_LABELS:
            _remember_credential_taint(self._session_key, label, source)

    def record_ingress_taint(
        self,
        label: TaintLabel = TaintLabel.UNTRUSTED_INGRESS,
        source: str | None = None,
    ) -> None:
        """Record taint from an external inbound message (e.g. an untrusted channel webhook).

        ``reset_all_guards`` rebuilds the tracker when an agent run starts, so a label recorded before
        ``process_stream`` is gone before the first tool call; a host marks such a run with
        ``set_untrusted_ingress`` instead.
        """
        self.record(label, source)

    def record_tool_output(self, tool_name: str, tool_input: dict[str, object] | None = None) -> None:
        """Record taint from a tool's output, extracting source via safety metadata."""
        from myrm_agent_harness.agent.security.tool_registry import resolve_safety_metadata

        meta = resolve_safety_metadata(tool_name)
        if not meta.taint_label:
            return

        try:
            label = TaintLabel(meta.taint_label)
        except ValueError:
            logger.warning("[TAINT] Invalid taint label '%s' for tool %s", meta.taint_label, tool_name)
            return

        source = None
        extractor_failed = False
        if tool_input and meta.taint_extractor:
            if callable(meta.taint_extractor):
                try:
                    source = meta.taint_extractor(tool_input)
                except Exception as e:
                    logger.warning("[TAINT] Extractor failed for %s: %s", tool_name, e)
                    extractor_failed = True
            elif isinstance(meta.taint_extractor, str):
                val = tool_input.get(meta.taint_extractor)
                if val:
                    source = str(val)

        # For conditional taint tools (e.g. file_read_tool only taints on secret files):
        if label == TaintLabel.SECRET and meta.taint_extractor and source is None and not extractor_failed:
            return

        self.record(label, source if source else None)

    def check_sink(
        self,
        tool_name: str,
        tool_input: dict[str, object] | None = None,
        trusted_hosts: Collection[str] | None = None,
    ) -> dict[TaintLabel, set[str]] | None:
        """Check if calling this tool violates any taint policy.

        Returns a dictionary mapping conflicting TaintLabels to their sources, or None if clean or the call is a
        fetch or a navigation whose ``url`` / ``urls`` values are all on the trusted list. A call of any other tool is
        never exempt, whatever arguments it carries.
        """
        permission = resolve_permission_type(tool_name, tool_input)

        # One untrusted URL among several keeps the call a sink: the data could leave through it.
        if trusted_hosts and tool_input and permission in URL_BEARING_PERMISSIONS:
            hosts = url_arg_hosts(tool_input)
            if hosts and all(host_matches(host, trusted_hosts) for host in hosts):
                return None

        blocked = set(TAINT_SINK_POLICIES.get(tool_name, frozenset()))

        # Registered third-party-visible tools are dynamic sinks for credential-class taints:
        # the server registers the connector send-class tools and the server-owned outbound
        # tools into the dimension, so a session that has read secrets must not
        # send anything through them without human approval. PII_SENSITIVE is blocked here
        # as well, so recording it has a sink that can enforce it.
        from myrm_agent_harness.core.security.tool_registry import is_registered_third_party_visible

        if is_registered_third_party_visible(tool_name):
            blocked.update({TaintLabel.SECRET, TaintLabel.PII_SENSITIVE})

        # Dynamic sink escalation: with SECRET taint in the session, command text shaped like a network transfer is an
        # egress, whether the bash tool runs it or a running process receives it on stdin.
        if (
            TaintLabel.SECRET in self._taints
            and tool_input
            and _BASH_EGRESS_RE.search(command_text(permission, tool_input))
        ):
            blocked.add(TaintLabel.SECRET)

        if not blocked:
            return None

        conflict_labels = set(self._taints.keys()) & blocked
        if not conflict_labels:
            return None

        return {label: self._taints[label] for label in conflict_labels}

    @property
    def labels(self) -> frozenset[TaintLabel]:
        return frozenset(self._taints.keys())

    @property
    def is_tainted(self) -> bool:
        return bool(self._taints)


_taint_tracker_var: ContextVar[TaintTracker] = ContextVar("taint_tracker")

# The server runs every turn, an approval resume included, as its own asyncio task, so a ContextVar dies with the
# turn. The credential-class labels of a session therefore live in a process-level store keyed by the approval
# session the run was opened under; a run that carries no session key keeps them in its own context instead. Both die
# with the process: a restarted server starts every session untainted.
#
# Past this many tainted sessions the least recently used one starts untainted again. The cap only bounds memory:
# a session leaves an entry only once it recorded a credential-class label.
_MAX_TAINT_SESSIONS = 10_000
_SESSION_TAINTS: dict[str, dict[TaintLabel, set[str]]] = {}
_CONTEXT_TAINTS: ContextVar[dict[TaintLabel, set[str]] | None] = ContextVar("context_taints", default=None)
_STORE_LOCK = threading.Lock()


def _find_store(session_key: str) -> dict[TaintLabel, set[str]] | None:
    """The credential taints kept for ``session_key`` ("" = this context's own); the caller holds the lock."""
    if not session_key:
        return _CONTEXT_TAINTS.get()
    store = _SESSION_TAINTS.pop(session_key, None)
    if store is not None:
        _SESSION_TAINTS[session_key] = store  # re-inserted last: the dict order is the recency order
    return store


def _open_store(session_key: str) -> dict[TaintLabel, set[str]]:
    """Like ``_find_store``, creating the store (and evicting the least recently used one at the cap) when absent."""
    store = _find_store(session_key)
    if store is None:
        store = {}
        if session_key:
            while len(_SESSION_TAINTS) >= _MAX_TAINT_SESSIONS:
                del _SESSION_TAINTS[next(iter(_SESSION_TAINTS))]
            _SESSION_TAINTS[session_key] = store
        else:
            _CONTEXT_TAINTS.set(store)
    return store


def _remember_credential_taint(session_key: str, label: TaintLabel, source: str | None) -> None:
    """Keep a credential-class label for the session; a label without a source is kept as well."""
    with _STORE_LOCK:
        sources = _open_store(session_key).setdefault(label, set())
        if source:
            sources.add(source)


def _session_tracker(session_key: str) -> TaintTracker:
    """A tracker that starts with the credential taints its session already holds."""
    tracker = TaintTracker(session_key)
    with _STORE_LOCK:
        # A run without a session key keeps its labels in the store of its context, which must exist before a task
        # copies that context: a label recorded in the copy would otherwise create the store there, and lose it.
        stored = _find_store(session_key) if session_key else _open_store(session_key)
        if stored:
            tracker._taints.update({label: set(sources) for label, sources in stored.items()})
    return tracker


def get_taint_tracker() -> TaintTracker:
    """Get the TaintTracker for the current async context.

    Creates one if none exists (lazy initialization): it starts with the credential taints its session holds.
    """
    try:
        return _taint_tracker_var.get()
    except LookupError:
        tracker = _session_tracker(approval_session_var.get())
        _taint_tracker_var.set(tracker)
        return tracker


def reset_taint_tracker(*, persist_session: bool = True) -> None:
    """Start the taint state of a run; call at the start of each Agent run.

    Credential-class labels (SECRET, PII_SENSITIVE) carry over from the run's session and are written back to it as
    the run records them; network-class labels start empty. ``persist_session=False`` is for an unattended run
    (cron, kanban, goal, eval). Its session key names a job, a task, a chat or an eval session that every execution
    reuses, so an execution starts clean and leaves nothing behind: taint does not pass from one unattended execution
    to the next, nor from it to an attended turn with the same key.
    """
    if persist_session:
        _taint_tracker_var.set(_session_tracker(approval_session_var.get()))
    else:
        _taint_tracker_var.set(TaintTracker())


def reset_taint_session() -> None:
    """End the current session's taint: forget its credential-class labels; call when the session truly ends."""
    session_key = approval_session_var.get()
    with _STORE_LOCK:
        if session_key:
            _SESSION_TAINTS.pop(session_key, None)
        else:
            _CONTEXT_TAINTS.set(None)
    _taint_tracker_var.set(TaintTracker(session_key))


def clear_all_taint_sessions_for_tests() -> None:
    """Forget the credential-class labels of every session, so no test inherits another's; for test isolation only."""
    with _STORE_LOCK:
        _SESSION_TAINTS.clear()
        _CONTEXT_TAINTS.set(None)
    _taint_tracker_var.set(TaintTracker(approval_session_var.get()))
