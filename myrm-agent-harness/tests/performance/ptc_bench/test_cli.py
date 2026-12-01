"""The command line: argument forms, the three subcommands and the files they write."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from tests.performance.ptc_bench import __main__ as cli
from tests.performance.ptc_bench.e2e_types import Pricing
from tests.performance.ptc_bench.floor_probe import FloorRow
from tests.performance.ptc_bench.nested_probe import NestedCoverage
from tests.performance.ptc_bench.offline import CatalogReport, FloorReport, OfflineReport
from tests.performance.ptc_bench.search_probe import HeldoutSearch, SearchRow
from tests.performance.ptc_bench.volumes import ArmVolume, OpenApiVolume

SCRIPTED_AGENT = "tests.performance.ptc_bench.scripted_agent:ScriptedAgent"


class TestArguments:
    def test_a_comparison_reads_candidate_then_baseline(self) -> None:
        comparison = cli._pair("only:off", confirmatory=True)
        assert (comparison.candidate, comparison.baseline, comparison.confirmatory) == ("only", "off", True)

    @pytest.mark.parametrize("text", ["only", "only:", ":off", ""])
    def test_a_comparison_needs_both_arms(self, text: str) -> None:
        with pytest.raises(ValueError, match="CANDIDATE:BASELINE"):
            cli._pair(text, confirmatory=False)

    def test_pricing_has_three_or_four_prices(self) -> None:
        assert cli._pricing("2,0.5,8") == Pricing(2.0, 0.5, 8.0)
        assert cli._pricing("2,0.5,8,2.5") == Pricing(2.0, 0.5, 8.0, 2.5)
        for text in ("2,0.5", "1,2,3,4,5"):
            with pytest.raises(ValueError, match="pricing"):
                cli._pricing(text)

    def test_an_executor_is_named_by_module_and_factory(self) -> None:
        assert callable(cli._executor(SCRIPTED_AGENT))
        for text in ("no_colon", ":factory", "module:"):
            with pytest.raises(ValueError, match="module:factory"):
                cli._executor(text)


class TestE2ECommand:
    @staticmethod
    def _tasks(tmp_path: Path) -> Path:
        path = tmp_path / "tasks.json"
        path.write_text(
            json.dumps([{"id": f"t{i}", "prompt": f"do {i}", "expected": "x"} for i in range(4)]), encoding="utf-8"
        )
        return path

    def test_runs_every_arm_writes_the_records_and_the_report(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        records, report = tmp_path / "runs.jsonl", tmp_path / "report.json"
        argv = ["e2e", "--tasks", str(self._tasks(tmp_path)), "--executor", SCRIPTED_AGENT, "--pricing", "2,0.5,8"]
        argv += ["--repeats", "1", "--records", str(records), "--json", str(report)]
        assert cli.main(argv) == 0
        lines = records.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 4 * 3
        assert {json.loads(line)["arm"] for line in lines} == {"off", "auto", "only"}
        written = json.loads(report.read_text(encoding="utf-8"))
        assert [arm["arm"] for arm in written["arms"]] == ["off", "auto", "only"]
        assert [(c["candidate"], c["baseline"], c["confirmatory"]) for c in written["comparisons"]] == [
            ("auto", "off", False),
            ("only", "off", False),
        ]
        output = capsys.readouterr().out
        assert "exploratory" in output and "paired differences" in output

    def test_confirmatory_comparisons_are_capped_at_two(self, tmp_path: Path) -> None:
        argv = ["e2e", "--tasks", str(self._tasks(tmp_path)), "--executor", SCRIPTED_AGENT, "--pricing", "2,0.5,8"]
        for pair in ("auto:off", "only:off", "only:auto"):
            argv += ["--confirm", pair]
        with pytest.raises(ValueError, match="confirmatory"):
            cli.main(argv)


class TestDriftCommand:
    def test_reads_a_jsonl_export_and_writes_the_report(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        facts = {"wire_chars": 4_000, "wire_msgs_tokens": 600, "wire_tools_tokens": 400, "wire_prompt_tokens": 1_200}
        lines = [json.dumps({**facts, "wire_model": "model-a", "wire_hash": f"{i:016x}"}) for i in range(5)]
        lines.insert(2, json.dumps({"turn": "no sample"}))
        samples, out = tmp_path / "turns.jsonl", tmp_path / "drift.json"
        samples.write_text("\n".join(lines), encoding="utf-8")
        assert cli.main(["drift", str(samples), "--min-samples", "3", "--json", str(out)]) == 0
        (model,) = json.loads(out.read_text(encoding="utf-8"))["models"]
        assert (model["model"], model["samples"], model["enough"], model["provider_per_local_p50"]) == (
            "model-a",
            5,
            True,
            1.2,
        )
        assert "model-a" in capsys.readouterr().out


class TestOfflineCommand:
    @staticmethod
    def _report() -> OfflineReport:
        volume = ArmVolume("off", 1, 10, 0, 0, 0, 0, 0, 0.0, 10)
        return OfflineReport(
            meta={"python": "3", "platform": "p", "tokenizer": "t"},
            thresholds={"per_server_tokens": 1, "aggregate_tokens": 2},
            catalogs=(CatalogReport("c", 1, 1, (volume,), ()),),
            openapi=OpenApiVolume(1, 1, 10, 15_000, "direct"),
            nested=NestedCoverage(1, {"top": 1.0}, {"top": 1.0}, 1, {"top": 1.0}),
            heldout=HeldoutSearch(2, SearchRow("zh", "all", 4, 0.5, 0.75, 0.6, 0.25, 0.1, 0.2), 3, 1),
            floor=FloorReport(2048, (FloorRow("w", 1, False, "", 0.1, 0.2, 0.3),)),
            security=None,
        )

    def test_runs_the_measurement_and_prints_and_writes_it(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[bool] = []

        async def fake(*, security: bool) -> OfflineReport:
            asked.append(security)
            return self._report()

        monkeypatch.setattr(cli, "run_offline", fake)
        out = tmp_path / "offline.json"
        assert cli.main(["offline", "--no-security", "--json", str(out)]) == 0
        assert asked == [False]
        assert json.loads(out.read_text(encoding="utf-8"))["floor"]["call_budget"] == 2048
        assert "prompt volume per arm" in capsys.readouterr().out

    def test_the_production_logs_stay_quiet_while_it_runs_and_come_back_after(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        levels: list[int] = []

        async def fake(*, security: bool) -> OfflineReport:
            levels.append(logging.root.manager.disable)
            return self._report()

        monkeypatch.setattr(cli, "run_offline", fake)
        logging.disable(logging.ERROR)
        try:
            assert cli.main(["offline", "--no-security"]) == 0
            assert logging.root.manager.disable == logging.ERROR
        finally:
            logging.disable(logging.NOTSET)
        assert levels == [logging.WARNING]
