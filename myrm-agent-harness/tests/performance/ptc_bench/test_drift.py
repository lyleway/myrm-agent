"""The drift report: parsing of the online wire samples and the per-model ratio."""

from __future__ import annotations

import json

import pytest

from tests.performance.ptc_bench.drift import (
    UNKNOWN_MODEL,
    WireSample,
    build_drift,
    load_samples,
    parse_sample,
)


def _record(**overrides: object) -> dict[str, object]:
    record: dict[str, object] = {
        "wire_chars": 4_000,
        "wire_msgs_tokens": 600,
        "wire_tools_tokens": 400,
        "wire_prompt_tokens": 1_200,
        "wire_model": "model-a",
        "wire_hash": "0123456789abcdef",
    }
    record.update(overrides)
    return record


def _sample(
    provider: int, *, local: int = 1_000, tools: int = 400, model: str = "model-a", digest: str = "d"
) -> WireSample:
    return WireSample(
        model=model, chars=4_000, local_tokens=local, tools_tokens=tools, provider_tokens=provider, digest=digest
    )


class TestParseSample:
    def test_reads_every_fact(self) -> None:
        sample = parse_sample(_record(), line=1)
        assert sample == WireSample("model-a", 4_000, 1_000, 400, 1_200, "0123456789abcdef")

    def test_a_turn_without_a_hash_took_no_sample(self) -> None:
        assert parse_sample({"turns": 3, "wire_prompt_tokens": 10}, line=1) is None

    def test_a_missing_model_is_reported_as_unknown(self) -> None:
        record = _record()
        del record["wire_model"]
        sample = parse_sample(record, line=1)
        assert sample is not None and sample.model == UNKNOWN_MODEL
        sample = parse_sample(_record(wire_model=""), line=1)
        assert sample is not None and sample.model == UNKNOWN_MODEL

    @pytest.mark.parametrize(
        "overrides",
        [
            {"wire_chars": "4000"},
            {"wire_msgs_tokens": -1},
            {"wire_tools_tokens": True},
            {"wire_prompt_tokens": 0},
            {"wire_msgs_tokens": 0, "wire_tools_tokens": 0},
            {"wire_hash": ""},
            {"wire_model": 7},
        ],
    )
    def test_a_malformed_fact_is_an_error_that_names_the_line(self, overrides: dict[str, object]) -> None:
        with pytest.raises(ValueError, match="line 9"):
            parse_sample(_record(**overrides), line=9)

    def test_a_missing_count_is_an_error(self) -> None:
        record = _record()
        del record["wire_prompt_tokens"]
        with pytest.raises(ValueError, match="wire_prompt_tokens"):
            parse_sample(record, line=2)


class TestLoadSamples:
    def test_skips_blank_lines_and_turns_without_samples(self) -> None:
        lines = [
            json.dumps(_record()),
            "",
            "   ",
            json.dumps({"turn": 1}),
            json.dumps(_record(wire_hash="fedcba9876543210")),
        ]
        assert [sample.digest for sample in load_samples(lines)] == ["0123456789abcdef", "fedcba9876543210"]

    def test_a_line_that_is_not_an_object_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="line 2"):
            load_samples([json.dumps(_record()), "[1, 2]"])

    def test_invalid_json_is_an_error(self) -> None:
        with pytest.raises(json.JSONDecodeError):
            load_samples(["{not json"])


class TestBuildDrift:
    def test_a_constant_ratio_has_equal_percentiles(self) -> None:
        report = build_drift([_sample(1_200, digest=f"d{i}") for i in range(40)])
        (model,) = report.models
        assert (model.provider_per_local_p05, model.provider_per_local_p50, model.provider_per_local_p95) == (
            1.2,
            1.2,
            1.2,
        )
        assert model.enough and model.samples == 40
        assert model.tools_share_p50 == pytest.approx(0.4)
        assert model.chars_per_provider_token_p50 == pytest.approx(4_000 / 1_200, abs=1e-3)

    def test_percentiles_come_from_the_observed_ratios(self) -> None:
        samples = [_sample(1_000 + 10 * i, digest=f"d{i}") for i in range(100)]  # ratios 1.00 .. 1.99
        (model,) = build_drift(samples).models
        assert model.provider_per_local_p05 == pytest.approx(1.05)
        assert model.provider_per_local_p50 == pytest.approx(1.5)
        assert model.provider_per_local_p95 == pytest.approx(1.95)

    def test_models_are_reported_apart_and_the_most_sampled_comes_first(self) -> None:
        samples = [_sample(1_100, model="small", digest="s")] * 3 + [_sample(1_300, model="big", digest="b")] * 5
        report = build_drift(samples, min_samples=4)
        assert [(m.model, m.samples, m.enough) for m in report.models] == [("big", 5, True), ("small", 3, False)]
        assert report.models[0].provider_per_local_p50 == 1.3

    def test_identical_wires_that_the_provider_counted_differently_are_flagged(self) -> None:
        samples = [
            _sample(1_200, digest="same"),
            _sample(1_200, digest="same"),
            _sample(1_200, digest="drifts"),
            _sample(1_260, digest="drifts"),
            _sample(1_200, digest="once"),
        ]
        (model,) = build_drift(samples).models
        assert (model.repeated_wires, model.disagreeing_wires) == (2, 1)

    def test_a_model_with_exactly_the_minimum_samples_has_enough(self) -> None:
        samples = [_sample(1_200, digest=f"d{i}") for i in range(30)]
        assert build_drift(samples, min_samples=30).models[0].enough
        assert not build_drift(samples[:29], min_samples=30).models[0].enough

    def test_no_samples_give_an_empty_report(self) -> None:
        assert build_drift([]).models == ()
