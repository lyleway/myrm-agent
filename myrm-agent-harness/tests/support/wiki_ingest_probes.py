"""Probes over what a wiki ingestion hands on.

[INPUT]
- toolkits.wiki.pipeline.raw_gate::publish_raw, RawPublishResult (POS: the gate every raw source passes)
- toolkits.wiki::WikiCompiler (POS: the compile queue a published raw file is handed to)

[OUTPUT]
- record_raw_gate_results: pass-through recorder of every answer the raw gate gives
- record_compile_queue: stand-in for the compile queue that lists the raw files handed to it

[POS]
Harness pytest-only helper. What an ingestion does shows in two places, the raw gate's answer for the source and the raw
file it queues for compiling; the real-model wiki chain and the verdict tests of an ingested path both read exactly
these. Both probes go through ``monkeypatch``, so they undo themselves with the test.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki import WikiCompiler, WikiStructure
from myrm_agent_harness.toolkits.wiki.pipeline import raw_gate
from myrm_agent_harness.toolkits.wiki.pipeline.raw_gate.types import RawGateCaller, RawPublishRequest, RawPublishResult


def record_raw_gate_results(monkeypatch: pytest.MonkeyPatch) -> list[RawPublishResult]:
    """Every answer the raw gate gives from now on, in call order; the gate itself runs unchanged."""
    results: list[RawPublishResult] = []
    original = raw_gate.publish_raw

    async def recording(
        structure: WikiStructure, request: RawPublishRequest, *, caller: RawGateCaller
    ) -> RawPublishResult:
        result = await original(structure, request, caller=caller)
        results.append(result)
        return result

    monkeypatch.setattr(raw_gate, "publish_raw", recording)
    return results


def record_compile_queue(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The raw files handed to the compile queue from now on, instead of compiling them with a second model run."""
    queued: list[Path] = []
    monkeypatch.setattr(WikiCompiler, "enqueue_file", lambda self, file_path: queued.append(file_path))
    return queued
