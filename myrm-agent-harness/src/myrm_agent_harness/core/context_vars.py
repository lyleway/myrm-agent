"""Cross-layer context variables shared by both agent/ and toolkits/.

ContextVars defined here can be safely imported from any layer without
introducing forbidden dependencies (e.g. toolkits/ → agent/).

[INPUT]
- (none at runtime — stdlib ContextVar and zoneinfo; core.security.types::AccessRoot only for typing)

[OUTPUT]
- user_timezone_var: User timezone string (e.g. "Asia/Shanghai")
- request_timezone: The requester's zone name when it is a real IANA zone, else None
- datetime_injection_enabled_var: Whether to inject timestamps into messages
- prompt_routing_key_var: Session-scoped routing key for OpenAI prompt cache affinity
- workspace_root_var: Sandbox workspace root for toolkit spill paths
- chat_id_var: Active chat/session id for per-session spill directories
- approval_session_var: Approval-routing session key shared by agent/ and toolkits/
- protected_paths_var: Goal-scoped protected path patterns every write channel must honour
- session_access_roots_var: The session grants as the host seeds them before a run starts
- AccessGrants / access_grants_var / open_access_grants: Every directory this run may reach beyond the workspace
  (declared, remembered for the session, approved for one call), mutable across graph nodes; declared roots are
  real paths from the moment the run opens
- standing_access_roots / reachable_access_roots: The ones that outlast a call, and all of them right now
- current_tool_call_id_var: The call the tool body is running inside (set by the tool-call middleware)
- approval_notes_var: The human's notes on this run's approvals, keyed by tool call id
- publish_approval_notes / stash_approval_note / claim_approval_note: the note hand-off
- publish_approved_script_calls / approve_script_call / is_script_call_approved: which bash calls a person approved to
  run a script that calls MCP tools
- SourceIndexer / source_indexer_var: The run's source numbering. A tool numbers the sources of its result with it,
  so the number the model reads is the index of the card the stream issues for that source
- scoped_value: Bind a ContextVar for a ``with`` block and restore what it held on exit

[POS]
Foundation ContextVar registry. Eliminates coupling between agent/ and toolkits/
by providing a neutral location for runtime context that both layers need.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from myrm_agent_harness.core.security.types import AccessRoot

user_timezone_var: ContextVar[str | None] = ContextVar("user_timezone", default=None)
datetime_injection_enabled_var: ContextVar[bool] = ContextVar("datetime_injection_enabled", default=True)


def request_timezone() -> str | None:
    """The zone of the request this code runs in; None when it carries none or a name that is not a real zone.

    The name comes from the client, so it is checked once here: every reader then gets a name ``ZoneInfo`` accepts.
    """
    name = (user_timezone_var.get() or "").strip()
    if not name:
        return None
    try:
        ZoneInfo(name)
    except (ValueError, OSError, KeyError):
        return None
    return name


# OpenAI prompt_cache_key routing hint — set per-session to maximize KV cache hit
# rate by ensuring requests from the same session route to the same inference node.
prompt_routing_key_var: ContextVar[str | None] = ContextVar("prompt_routing_key", default=None)

workspace_root_var: ContextVar[str] = ContextVar("workspace_root", default="")
chat_id_var: ContextVar[str] = ContextVar("chat_id", default="")

# Approval-routing session key. Held here rather than in
# agent/middlewares/_session_context so the sandbox executor can resolve the
# active approval session without depending on agent/; the agent accessor
# keeps ``get_approval_session`` / ``set_approval_session`` for its callers.
approval_session_var: ContextVar[str] = ContextVar("approval_session_key", default="")

# Goal-scoped protected path patterns. Held here rather than in
# agent/middlewares/_session_context so the sandbox executor can enforce the same
# rules as the file tools and the shell pre-flight without depending on agent/.
protected_paths_var: ContextVar[tuple[str, ...]] = ContextVar("protected_paths", default=())

# The session grants a host seeds before a run starts, resolved and validated when granted
# (agent/security/session_access.py owns them). Once the run opens its ``AccessGrants`` they live there.
session_access_roots_var: ContextVar[tuple[AccessRoot, ...]] = ContextVar("session_access_roots", default=())


@dataclass(slots=True)
class AccessGrants:
    """The directories one run may reach beyond its workspace, by how long the person's say-so lasts.

    ``declared`` is what the policy names, fixed for the run; ``session`` is what the person asked to remember;
    ``once`` is what the approval of a single call opened, dropped at the next model response.
    """

    declared: tuple[AccessRoot, ...] = ()
    session: tuple[AccessRoot, ...] = ()
    once: tuple[AccessRoot, ...] = ()


# One mutable object per run, because LangGraph runs each node in a copy of the context: a grant rebound
# in the approval node would never reach the tool node, a grant written into this object does. Held here so
# the sandbox executor reaches the same directories the permission engine judged by, without depending on agent/.
access_grants_var: ContextVar[AccessGrants | None] = ContextVar("access_grants", default=None)


def open_access_grants(declared: tuple[AccessRoot, ...]) -> AccessGrants:
    """Open this run's grants, keeping the session grants the host seeded. Called once per run, before the graph streams.

    The declared roots become real paths here, as the session and one-call roots already are when they are granted:
    a root is then the directory it named at that moment, and a link put in its place later does not move it.
    """
    held = access_grants_var.get()
    session = held.session if held is not None else session_access_roots_var.get()
    real_declared = tuple(replace(root, path=os.path.realpath(os.path.expanduser(root.path))) for root in declared)
    grants = AccessGrants(declared=real_declared, session=session)
    access_grants_var.set(grants)
    return grants


def standing_access_roots() -> tuple[AccessRoot, ...]:
    """The directories that outlast a single call: what the policy declares and what the session granted."""
    grants = access_grants_var.get()
    if grants is None:
        return session_access_roots_var.get()
    return (*grants.declared, *grants.session)


def reachable_access_roots() -> tuple[AccessRoot, ...]:
    """Every directory the run may reach beyond its workspace right now, a call's own approval included."""
    grants = access_grants_var.get()
    return (*standing_access_roots(), *(grants.once if grants is not None else ()))


# The tool call the running tool body belongs to. The tool-call middleware sets it around
# the dispatch so a gate can tell one call from another; tool bodies read it and never set it.
current_tool_call_id_var: ContextVar[str] = ContextVar("current_tool_call_id", default="")

# The human's notes on this run's approvals, keyed by tool call id. A gate the human answered
# stashes the note it read from the answer; the tool-call middleware claims it once the tool
# returned and appends it after the tool result. Held here so toolkits/ can stash without
# importing agent/, and as a mutable dict because LangGraph runs a tool body in a copied
# context: rebinding a ContextVar there would not be visible to the middleware, mutating the
# published dict is.
approval_notes_var: ContextVar[dict[str, str] | None] = ContextVar("approval_notes", default=None)


def publish_approval_notes() -> None:
    """Open this run's approval-note store. Called once per run, before the graph streams."""
    approval_notes_var.set({})


def stash_approval_note(note: str) -> None:
    """Record the human's note for the tool call currently running. A no-op without a note."""
    store = approval_notes_var.get()
    call_id = current_tool_call_id_var.get()
    if store is not None and call_id and note:
        store[call_id] = note


def claim_approval_note(call_id: str) -> str:
    """Take the note for ``call_id``, once; empty when the human left none."""
    store = approval_notes_var.get()
    if store is None:
        return ""
    return store.pop(call_id, "")


# The bash calls whose script a person approved, by tool call id. The approval step writes an id when a person
# approves a script that calls MCP tools; the bash tool reads it to tell the script's IPC server that a payment the
# script makes was approved. A mutable set for the same reason as the notes: the approval and the tool run in
# different copies of the context. Only a person's approval writes here: not the allowlist, not YOLO, not a reviewer.
approved_script_calls_var: ContextVar[set[str] | None] = ContextVar("approved_script_calls", default=None)


def publish_approved_script_calls() -> None:
    """Open this run's set of approved script calls. Called once per run, before the graph streams."""
    approved_script_calls_var.set(set())


def approve_script_call(call_id: str) -> None:
    """Record that a person approved the script of the bash call ``call_id``. A no-op outside a run."""
    approved = approved_script_calls_var.get()
    if approved is not None and call_id:
        approved.add(call_id)


def is_script_call_approved(call_id: str) -> bool:
    """Whether a person approved the script of the bash call ``call_id``."""
    approved = approved_script_calls_var.get()
    return approved is not None and call_id in approved


# Numbers a source for the model. Tools print a number in front of each source of their result before the stream
# knows the sources, so the run's ``SourceTracker.index_for`` is bound here at the start of the run and the number
# the model reads is the index of the card the stream issues for that source. Held here so toolkits/ can number
# sources without importing agent/. Unbound outside a run: a tool then numbers its own sources from 1.
SourceIndexer = Callable[[Mapping[str, object]], int]
source_indexer_var: ContextVar[SourceIndexer | None] = ContextVar("source_indexer", default=None)


@contextmanager
def scoped_value[T](var: ContextVar[T], value: T) -> Iterator[T]:
    """Bind ``var`` to ``value`` for the ``with`` block, and restore what it held when the block ends."""
    token = var.set(value)
    try:
        yield value
    finally:
        var.reset(token)
