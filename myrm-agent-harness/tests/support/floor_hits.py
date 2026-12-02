"""Read the hit counter of the path floor and its entry guards.

[INPUT]
- prometheus_client::REGISTRY (POS: the process registry the counter is registered in)

[OUTPUT]
- floor_hit_count: how many times a guard of the given kind has decided on its own in this process

[POS]
Red-line tests read the counter before and after a call and assert it moved by exactly the hits they expect, 1 for
the call a guard refuses and 0 for its benign control, so a guard that stops firing or fires on good input fails.
"""

from __future__ import annotations

from prometheus_client import REGISTRY


def floor_hit_count(kind: str) -> float:
    """The count of ``kind`` so far; 0 before the first hit."""
    value = REGISTRY.get_sample_value("myrm_security_floor_hits_total", {"kind": kind})
    return 0.0 if value is None else value
