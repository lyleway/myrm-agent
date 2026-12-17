"""Security and policy enforcement metrics.

[INPUT]
- (none — pure metrics definition)

[OUTPUT]
- policy_denial_total — Counter for blocked actions
- security_floor_hits_total — Counter for the hits of the path floor and its entry guards, by kind
- FloorHit — the closed set of kinds ``security_floor_hits_total`` is labelled with
- record_floor_hit — count one hit of a kind
- ptc_script_reads_total — Counter for the inline scripts the host read whole or could not read, by outcome
- ScriptRead — the closed set of outcomes ``ptc_script_reads_total`` is labelled with
- record_script_read — count one script of an outcome

[POS]
Harness-layer generic security monitoring metrics.
"""

from __future__ import annotations

from typing import Literal

from myrm_agent_harness.observability.metrics import create_counter

policy_denial_total = create_counter(
    "policy_denial_total",
    "Total number of actions blocked or redacted by security policy gate",
    ("policy", "action"),
)

# One label value per decision a guard takes on its own. The set is closed so the label stays low-cardinality;
# a hit records its kind and never the text of the parameter that caused it.
FloorHit = Literal[
    "path_segments_over_limit",  # typed text names more segments than any real path
    "budget_exhausted",  # a call's paths needed more segments than the call may spend
    "fold_applied",  # a reading too long to check whole was folded to its head, protected names and tail
    "fold_over_limit",  # even the folded reading names more segments than may be checked
    "special_file",  # a path leads to a device, pipe or socket
    "lexical_read_short_text",  # a short text spells a different path once its separators and dots are read
    "file_url_allowed",  # a ``file:`` URL in canonical form, read as the path it names
    "file_url_form",  # a ``file:`` URL not in canonical form (no leading slash, a backslash, another host, a port)
    "file_url_space_dotdot",  # ``file:`` followed by a space and a ``..`` segment
    "file_url_reserved_char",  # a canonical ``file:`` URL holding a bare query, fragment, brace or bracket character
    "file_url_escape",  # a canonical ``file:`` URL holding an escape outside the unambiguous ones
    "file_url_not_utf8",  # a canonical ``file:`` URL whose escapes are not strict UTF-8
    "file_url_edge_space",  # a canonical ``file:`` URL whose path loses characters when stripped
    "spend_ipc",  # a read script's MCP call refused at the IPC server because its tool looks like a payment or transfer
    "spend_ipc_unreadable",  # the same refusal for a script the host could not read, which no approval covers
]

security_floor_hits_total = create_counter(
    "security_floor_hits_total",
    "Total number of times a path floor or entry guard decided on its own, by kind (counts only, never parameter text)",
    ("kind",),
)


def record_floor_hit(kind: FloorHit) -> None:
    """Count one hit of *kind*; a no-op where ``prometheus_client`` is not installed."""
    if security_floor_hits_total:
        security_floor_hits_total.labels(kind=kind).inc()


# What the host made of an inline script that imports a skill, when the bash tool ran it.
ScriptRead = Literal["read", "unread"]

ptc_script_reads_total = create_counter(
    "ptc_script_reads_total",
    "Total number of inline PTC scripts run, by whether the host read the script whole (counts only; scripts that "
    "were never run, because they were rejected or refused first, are not counted)",
    ("outcome",),
)


def record_script_read(outcome: ScriptRead) -> None:
    """Count one script of *outcome*; a no-op where ``prometheus_client`` is not installed."""
    if ptc_script_reads_total:
        ptc_script_reads_total.labels(outcome=outcome).inc()


__all__ = [
    "FloorHit",
    "ScriptRead",
    "policy_denial_total",
    "ptc_script_reads_total",
    "record_floor_hit",
    "record_script_read",
    "security_floor_hits_total",
]
