"""Security and policy enforcement metrics.

[INPUT]
- (none — pure metrics definition)

[OUTPUT]
- policy_denial_total — Counter for blocked actions
- security_floor_hits_total — Counter for the hits of the path floor and its entry guards, by kind
- FloorHit — the closed set of kinds ``security_floor_hits_total`` is labelled with
- record_floor_hit — count one hit of a kind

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
FloorHit = Literal["path_segments_over_limit"]

security_floor_hits_total = create_counter(
    "security_floor_hits_total",
    "Total number of times a path floor or entry guard decided on its own, by kind (counts only, never parameter text)",
    ("kind",),
)


def record_floor_hit(kind: FloorHit) -> None:
    """Count one hit of *kind*; a no-op where ``prometheus_client`` is not installed."""
    if security_floor_hits_total:
        security_floor_hits_total.labels(kind=kind).inc()


__all__ = [
    "FloorHit",
    "policy_denial_total",
    "record_floor_hit",
    "security_floor_hits_total",
]
