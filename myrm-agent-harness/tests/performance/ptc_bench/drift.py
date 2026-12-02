"""How far the local token estimate sits from the provider's count, per model, read from the online wire samples.

[INPUT]
- .stats::quantile (POS: an observed value at a share of an ascending sequence)
- the ``tokenEconomics.turn_context`` objects of real turns, one JSON object per line (``wire_*`` facts written by agent.middlewares.context_pipeline.wire_probe)

[OUTPUT]
- WireSample, parse_sample(), load_samples(): the validated samples of such an export
- ModelDrift, DriftReport, build_drift(): the spread of provider tokens per local token, for each model

[POS]
The calibration of every token-based threshold rests on one ratio, provider-counted prompt tokens over locally estimated
ones, and it differs by model. This reads the ratio where it was measured, on real turns, and reports it as observed values
(5th, 50th and 95th percentile): the factor the ``o200k_base`` estimate is off by, the spread a decision based on the estimate
must tolerate, and how often one identical wire was counted two ways. A turn that took no sample has no ``wire_hash`` and is
skipped; a sample with a missing or malformed fact is an error, because a calibration built on guessed fields is worse than none.
"""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from tests.performance.ptc_bench.stats import quantile

UNKNOWN_MODEL = "(unknown)"
MIN_SAMPLES = 30

_COUNT_FACTS = ("wire_chars", "wire_msgs_tokens", "wire_tools_tokens", "wire_prompt_tokens")


@dataclass(frozen=True, slots=True)
class WireSample:
    model: str
    chars: int
    local_tokens: int  # the estimate of the messages plus the estimate of the tool schemas
    tools_tokens: int
    provider_tokens: int
    digest: str


@dataclass(frozen=True, slots=True)
class ModelDrift:
    model: str
    samples: int
    enough: bool  # at least ``min_samples``: below that the percentiles are anecdotes
    provider_per_local_p05: float
    provider_per_local_p50: float
    provider_per_local_p95: float
    tools_share_p50: float  # share of the local estimate that is tool schemas
    chars_per_provider_token_p50: float
    repeated_wires: int  # identical wires (same digest) sampled more than once
    disagreeing_wires: int  # of those, wires the provider counted differently


@dataclass(frozen=True, slots=True)
class DriftReport:
    min_samples: int
    models: tuple[ModelDrift, ...]  # most sampled first


def _count(record: Mapping[str, object], key: str, line: int) -> int:
    value = record.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"line {line}: {key} must be a non-negative integer, got {value!r}")
    return value


def parse_sample(record: Mapping[str, object], line: int) -> WireSample | None:
    """The sample in one ``turn_context`` object, or ``None`` for a turn that took none."""
    if "wire_hash" not in record:
        return None
    digest = record["wire_hash"]
    model = record.get("wire_model", "")
    if not isinstance(digest, str) or not digest or not isinstance(model, str):
        raise ValueError(f"line {line}: wire_hash must be a non-empty string and wire_model a string")
    counts = {key: _count(record, key, line) for key in _COUNT_FACTS}
    local = counts["wire_msgs_tokens"] + counts["wire_tools_tokens"]
    if local == 0 or counts["wire_prompt_tokens"] == 0:
        raise ValueError(
            f"line {line}: a sampled wire has tokens, got local {local} and provider {counts['wire_prompt_tokens']}"
        )
    return WireSample(
        model=model or UNKNOWN_MODEL,
        chars=counts["wire_chars"],
        local_tokens=local,
        tools_tokens=counts["wire_tools_tokens"],
        provider_tokens=counts["wire_prompt_tokens"],
        digest=digest,
    )


def load_samples(lines: Iterable[str]) -> list[WireSample]:
    samples: list[WireSample] = []
    for number, text in enumerate(lines, start=1):
        if not text.strip():
            continue
        record = json.loads(text)
        if not isinstance(record, dict):
            raise ValueError(f"line {number}: expected a JSON object")
        sample = parse_sample(record, number)
        if sample is not None:
            samples.append(sample)
    return samples


def _model_drift(model: str, samples: Sequence[WireSample], min_samples: int) -> ModelDrift:
    ratios = sorted(sample.provider_tokens / sample.local_tokens for sample in samples)
    by_wire: dict[str, set[int]] = defaultdict(set)
    seen: dict[str, int] = defaultdict(int)
    for sample in samples:
        by_wire[sample.digest].add(sample.provider_tokens)
        seen[sample.digest] += 1
    repeated = [digest for digest, count in seen.items() if count > 1]
    return ModelDrift(
        model=model,
        samples=len(samples),
        enough=len(samples) >= min_samples,
        provider_per_local_p05=round(quantile(ratios, 0.05), 4),
        provider_per_local_p50=round(quantile(ratios, 0.5), 4),
        provider_per_local_p95=round(quantile(ratios, 0.95), 4),
        tools_share_p50=round(statistics.median(s.tools_tokens / s.local_tokens for s in samples), 4),
        chars_per_provider_token_p50=round(statistics.median(s.chars / s.provider_tokens for s in samples), 3),
        repeated_wires=len(repeated),
        disagreeing_wires=sum(len(by_wire[digest]) > 1 for digest in repeated),
    )


def build_drift(samples: Sequence[WireSample], *, min_samples: int = MIN_SAMPLES) -> DriftReport:
    grouped: dict[str, list[WireSample]] = defaultdict(list)
    for sample in samples:
        grouped[sample.model].append(sample)
    models = sorted(
        (_model_drift(model, group, min_samples) for model, group in grouped.items()), key=lambda m: -m.samples
    )
    return DriftReport(min_samples=min_samples, models=tuple(models))
