"""What a memoised call's request fingerprint ignores: the prompt-cache markers, and nothing else.

A marker steers the provider's cache, never the answer, and a replay may place it differently (another cache tier,
an endpoint that refuses it). If it split the key, a replayed turn would pay for the model again.
"""

from __future__ import annotations

import copy

from myrm_agent_harness.infra.memo import context_fingerprint

FIVE_MINUTES = {"type": "ephemeral"}
ONE_HOUR = {"type": "ephemeral", "ttl": "1h"}
PARAMS = {"temperature": 0.7, "max_tokens": 1024, "stream": True}


def _conversation(
    *,
    system_marker: dict[str, str] | None = None,
    part_marker: dict[str, str] | None = None,
    rules: str = "rules",
    text: str = "hi",
) -> list[dict[str, object]]:
    system: dict[str, object] = {"role": "system", "content": rules}
    if system_marker is not None:
        system["cache_control"] = system_marker
    part: dict[str, object] = {"type": "text", "text": text}
    if part_marker is not None:
        part["cache_control"] = part_marker
    return [system, {"role": "user", "content": [part]}]


def test_a_request_without_markers_keeps_the_fingerprint_it_always_had() -> None:
    """The ledger persists fingerprints: a different encoding would make every recorded answer unreachable."""
    assert (
        context_fingerprint(_conversation(), PARAMS)
        == "e9fa155190049612c2317de690eea5250d33a4399f1b6a4d9dbf347f72561533"
    )


def test_a_marker_on_a_message_does_not_change_the_fingerprint() -> None:
    marked = _conversation(system_marker=FIVE_MINUTES)

    assert context_fingerprint(marked, PARAMS) == context_fingerprint(_conversation(), PARAMS)


def test_a_marker_on_a_content_part_does_not_change_the_fingerprint() -> None:
    marked = _conversation(part_marker=FIVE_MINUTES)

    assert context_fingerprint(marked, PARAMS) == context_fingerprint(_conversation(), PARAMS)


def test_the_cache_tier_of_a_marker_does_not_change_the_fingerprint() -> None:
    five = _conversation(system_marker=FIVE_MINUTES, part_marker=FIVE_MINUTES)
    hour = _conversation(system_marker=ONE_HOUR, part_marker=ONE_HOUR)

    assert context_fingerprint(five, PARAMS) == context_fingerprint(hour, PARAMS)


def test_the_content_a_marker_sits_on_still_counts() -> None:
    fingerprints = {
        context_fingerprint(_conversation(system_marker=FIVE_MINUTES, part_marker=FIVE_MINUTES), PARAMS),
        context_fingerprint(
            _conversation(system_marker=FIVE_MINUTES, part_marker=FIVE_MINUTES, rules="other rules"), PARAMS
        ),
        context_fingerprint(_conversation(system_marker=FIVE_MINUTES, part_marker=FIVE_MINUTES, text="bye"), PARAMS),
    }

    assert len(fingerprints) == 3


def test_fingerprinting_leaves_the_callers_markers_in_place() -> None:
    marked = _conversation(system_marker=FIVE_MINUTES, part_marker=ONE_HOUR)
    snapshot = copy.deepcopy(marked)

    context_fingerprint(marked, PARAMS)

    assert marked == snapshot
