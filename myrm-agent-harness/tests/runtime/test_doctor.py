"""Tests for runtime/doctor.py - Global Doctor diagnostics."""

from __future__ import annotations

import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from myrm_agent_harness.runtime.diagnostics.compliance import ComplianceCheck
from myrm_agent_harness.runtime.diagnostics.doctor import (
    Doctor,
    _get_module_version,
    run_global_doctor,
)
from myrm_agent_harness.runtime.diagnostics.doctor_cli import format_styled_report
from myrm_agent_harness.toolkits.browser.doctor import CheckStatus, DoctorCheckResult, DoctorReport


class TestPythonVersionCheck:
    @pytest.mark.asyncio
    async def test_current_python_passes(self) -> None:
        result = await Doctor()._check_python()
        assert result.status == CheckStatus.OK
        assert result.name == "python"
        version_str = f"{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}"
        assert version_str in result.message

    @pytest.mark.asyncio
    async def test_old_python_fails(self) -> None:
        with patch.object(sys, "version_info", (3, 12, 0, "final", 0)):
            result = await Doctor()._check_python()
            assert result.status == CheckStatus.ERROR
            assert result.fix is not None
            assert "Update to 3.13+" in result.fix


class TestPythonEnvironmentIsolationCheck:
    @pytest.mark.asyncio
    async def test_clean_environment_passes(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            result = await Doctor()._check_python_environment_isolation()
            assert result.status == CheckStatus.OK
            assert result.name == "python_env_isolation"
            assert "Clean Python runtime environment" in result.message

    @pytest.mark.asyncio
    async def test_polluted_environment_warns(self) -> None:
        with patch.dict("os.environ", {"PYTHONPATH": "/opt/host/site-packages", "PYTHONHOME": "/opt/host"}, clear=True):
            result = await Doctor()._check_python_environment_isolation()
            assert result.status == CheckStatus.WARNING
            assert result.name == "python_env_isolation"
            assert "PYTHONPATH=" in result.message
            assert "unset PYTHONPATH" in (result.fix or "")


class TestCoreDependenciesCheck:
    @pytest.mark.asyncio
    async def test_all_installed(self) -> None:
        result = await Doctor()._check_core_deps()
        assert result.status == CheckStatus.OK
        assert result.name == "core_deps"

    @pytest.mark.asyncio
    async def test_missing_dependency(self) -> None:
        with patch("myrm_agent_harness.runtime.diagnostics.doctor._cached_find_spec", return_value=None):
            result = await Doctor()._check_core_deps()
            assert result.status == CheckStatus.ERROR
            assert result.fix == "uv sync"


class TestOptionalDependenciesCheck:
    @pytest.mark.asyncio
    async def test_returns_list(self) -> None:
        results = await Doctor()._check_optional_deps()
        assert isinstance(results, list)
        assert len(results) > 0

    @pytest.mark.asyncio
    async def test_each_result_has_correct_name_prefix(self) -> None:
        results = await Doctor()._check_optional_deps()
        for r in results:
            assert r.name.startswith("opt_")


class TestLLMConfigCheck:
    @pytest.mark.asyncio
    async def test_both_configured(self) -> None:
        with patch.dict("os.environ", {"MYRM_MODEL_NAME": "gpt-4o", "MYRM_API_KEY": "sk-test1234567890"}):
            result = await Doctor()._check_llm_config()
            assert result.status == CheckStatus.OK
            assert "gpt-4o" in result.message

    @pytest.mark.asyncio
    async def test_both_missing(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            result = await Doctor()._check_llm_config()
            assert result.status == CheckStatus.ERROR


class TestRunGlobalDoctor:
    @pytest.mark.asyncio
    async def test_basic_run_no_browser(self) -> None:
        report = await run_global_doctor(include_browser=False)
        assert report.overall_healthy is not None
        assert "python" in report.checks
        assert "core_deps" in report.checks
        assert "llm_config" in report.checks
        assert "python_env_isolation" in report.checks

    @pytest.mark.asyncio
    async def test_no_browser_excludes_browser_checks(self) -> None:
        report = await run_global_doctor(include_browser=False)
        # In our refactored doctor, browser suite tasks are not even gathered
        # We can check if any browser specific checks are present
        browser_checks = [n for n in report.checks if n.startswith("browser_")]
        assert len(browser_checks) == 0


class TestRunIsolatesFailingChecks:
    @pytest.mark.asyncio
    async def test_cancelled_or_raising_check_does_not_sink_the_report(self) -> None:
        async def cancelled() -> DoctorCheckResult:
            raise asyncio.CancelledError

        async def broken() -> DoctorCheckResult:
            raise RuntimeError("boom")

        doctor = Doctor()
        doctor._tasks = [doctor._check_python, cancelled, broken]

        report = await doctor.run(include_browser=False)

        assert set(report.checks) == {"python"}


class TestFormatGlobalReport:
    @pytest.mark.asyncio
    async def test_format_produces_string(self) -> None:
        report = await run_global_doctor(include_browser=False)
        output = format_styled_report(report)
        assert isinstance(output, str)
        assert "Myrm Agent Harness" in output

    def test_format_deduplicates_recommendations(self) -> None:
        report = DoctorReport(
            checks={
                "a": DoctorCheckResult(name="a", status=CheckStatus.ERROR, message="fail", fix="uv sync"),
                "b": DoctorCheckResult(name="b", status=CheckStatus.ERROR, message="fail", fix="uv sync"),
            },
            summary="0/2 checks passed",
            overall_healthy=False,
            recommendations=["uv sync", "uv sync"],
        )
        # Using Doctor's internal build_report logic check or Mock
        dr = Doctor()
        final_rep = dr._build_report(report.checks)
        assert len(final_rep.recommendations) == 1
        assert final_rep.recommendations[0] == "uv sync"


class TestLLMConnectivity:
    @pytest.mark.asyncio
    async def test_missing_config_returns_error(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            result = await Doctor()._check_llm_connectivity()
            assert result.status == CheckStatus.ERROR

    @pytest.mark.asyncio
    async def test_successful_connectivity_probes_the_resolved_endpoint(self) -> None:
        mock_response = MagicMock()
        mock_response.status_code = 200
        client = AsyncMock()
        client.head = AsyncMock(return_value=mock_response)
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)

        with (
            patch.dict("os.environ", {"MYRM_MODEL_NAME": "anthropic/claude-sonnet-4-5", "MYRM_API_KEY": "sk-123"}),
            patch("myrm_agent_harness.infra.tls_compat.create_httpx_client", return_value=client),
        ):
            result = await Doctor()._check_llm_connectivity()
        assert result.status == CheckStatus.OK
        assert client.head.await_args.args[0] == "https://api.anthropic.com"

    @pytest.mark.asyncio
    async def test_custom_base_url_is_the_probe_target(self) -> None:
        mock_response = MagicMock()
        mock_response.status_code = 401
        client = AsyncMock()
        client.head = AsyncMock(return_value=mock_response)
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)

        env = {"MYRM_MODEL_NAME": "my-model", "MYRM_BASE_URL": "http://gateway.local/v1/", "MYRM_API_KEY": "k"}
        with (
            patch.dict("os.environ", env, clear=True),
            patch("myrm_agent_harness.infra.tls_compat.create_httpx_client", return_value=client),
        ):
            result = await Doctor()._check_llm_connectivity()
        assert result.status == CheckStatus.OK
        assert client.head.await_args.args[0] == "http://gateway.local/v1"

    @pytest.mark.asyncio
    async def test_unresolvable_model_is_an_error(self) -> None:
        with patch.dict("os.environ", {"MYRM_MODEL_NAME": "my-model", "MYRM_API_KEY": "k"}, clear=True):
            result = await Doctor()._check_llm_connectivity()
        assert result.status == CheckStatus.ERROR

    @pytest.mark.asyncio
    async def test_a_provider_that_is_addressed_per_resource_needs_a_base_url_to_be_probed(self) -> None:
        with patch.dict("os.environ", {"MYRM_MODEL_NAME": "azure/gpt-4", "MYRM_API_KEY": "k"}, clear=True):
            result = await Doctor()._check_llm_connectivity()
        assert result.status == CheckStatus.ERROR
        assert "No endpoint known for model 'azure/gpt-4'" in result.message

    @pytest.mark.asyncio
    async def test_a_server_error_from_the_endpoint_is_a_warning(self) -> None:
        response = MagicMock()
        response.status_code = 503
        client = AsyncMock()
        client.head = AsyncMock(return_value=response)
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)

        with (
            patch.dict("os.environ", {"MYRM_MODEL_NAME": "ollama/llama3.1"}, clear=True),
            patch("myrm_agent_harness.infra.tls_compat.create_httpx_client", return_value=client),
        ):
            result = await Doctor()._check_llm_connectivity()
        assert result.status == CheckStatus.WARNING
        assert "HTTP 503" in result.message

    @pytest.mark.asyncio
    async def test_an_endpoint_nobody_listens_on_is_an_error(self) -> None:
        client = AsyncMock()
        client.head = AsyncMock(side_effect=httpx.ConnectError("connection refused"))
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)

        with (
            patch.dict("os.environ", {"MYRM_MODEL_NAME": "ollama/llama3.1"}, clear=True),
            patch("myrm_agent_harness.infra.tls_compat.create_httpx_client", return_value=client),
        ):
            result = await Doctor()._check_llm_connectivity()
        assert result.status == CheckStatus.ERROR
        assert "unreachable" in result.message


ALL_COMPLIANCE_QUESTIONS = (
    "Q1_ROUTES_CLEAN",
    "Q2_REGISTRY_CLEAN",
    "Q3_CRON_CLEAN",
    "Q4_FILESYSTEM_CLEAN",
    "Q5_PROCESS_CLEAN",
    "Q6_VAULT_CLEAN",
)


def _passing_checks(*questions: str) -> list[ComplianceCheck]:
    return [(question, True, f"{question}-target", "") for question in questions]


class TestComplianceAudit:
    """The compliance row exists only when the embedder supplies checks and is green only when they cover every question.

    The audit flips a question only when a check fails, so a question nobody checked stays compliant.
    """

    @pytest.mark.asyncio
    async def test_default_doctor_reports_no_compliance_row(self) -> None:
        report = await Doctor().run(include_browser=False)

        assert "compliance_audit" not in report.checks

    @pytest.mark.asyncio
    async def test_checks_covering_every_question_report_ok(self) -> None:
        async def checks() -> list[ComplianceCheck]:
            return _passing_checks(*ALL_COMPLIANCE_QUESTIONS)

        row = (await Doctor(checks).run(include_browser=False)).checks["compliance_audit"]

        assert row.status == CheckStatus.OK
        assert "all 6 questions evaluated by 6 checks" in row.message
        assert "100/100" in row.message

    @pytest.mark.asyncio
    async def test_checks_covering_some_questions_name_the_ones_not_evaluated(self) -> None:
        async def checks() -> list[ComplianceCheck]:
            return _passing_checks("Q2_REGISTRY_CLEAN", "Q5_PROCESS_CLEAN")

        row = (await Doctor(checks).run(include_browser=False)).checks["compliance_audit"]

        assert row.status == CheckStatus.WARNING
        assert "evaluated 2 of 6 questions" in row.message
        assert "Q1_ROUTES_CLEAN" in row.message
        assert "Q2_REGISTRY_CLEAN" not in row.message
        assert row.fix is not None

    @pytest.mark.asyncio
    async def test_a_provider_with_nothing_to_evaluate_is_a_warning_not_compliance(self) -> None:
        async def nothing() -> list[ComplianceCheck]:
            return []

        row = (await Doctor(nothing).run(include_browser=False)).checks["compliance_audit"]

        assert row.status == CheckStatus.WARNING
        assert "evaluated 0 of 6 questions" in row.message

    @pytest.mark.asyncio
    async def test_a_failing_check_reports_a_warning_with_a_remediation_hint(self) -> None:
        async def checks() -> list[ComplianceCheck]:
            return [("Q2_REGISTRY_CLEAN", False, "tool_registry", "tools of a removed server are still registered")]

        row = (await Doctor(checks).run(include_browser=False)).checks["compliance_audit"]

        assert row.status == CheckStatus.WARNING
        assert "tool_registry" in (row.fix or "")

    @pytest.mark.asyncio
    async def test_a_provider_that_raises_is_reported_as_skipped(self) -> None:
        async def broken() -> list[ComplianceCheck]:
            raise RuntimeError("registry unreachable")

        row = (await Doctor(broken).run(include_browser=False)).checks["compliance_audit"]

        assert row.status == CheckStatus.WARNING
        assert "skipped" in row.message
        assert "registry unreachable" in row.message

    @pytest.mark.asyncio
    async def test_run_global_doctor_passes_the_provider_through(self) -> None:
        async def checks() -> list[ComplianceCheck]:
            return _passing_checks(*ALL_COMPLIANCE_QUESTIONS)

        report = await run_global_doctor(include_browser=False, compliance_checks=checks)

        assert report.checks["compliance_audit"].status == CheckStatus.OK


class TestGetModuleVersion:
    def test_known_module(self) -> None:
        # pytest is definitely here
        version = _get_module_version("pytest")
        assert version is not None

    def test_unknown_module(self) -> None:
        version = _get_module_version("nonexistent_module_xyz_123")
        assert version is None


class TestPlaintextSecretsHygiene:
    @pytest.mark.asyncio
    async def test_clean_environment_passes(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            result = await Doctor()._check_plaintext_secrets_hygiene()
            assert result.status == CheckStatus.OK
            assert result.name == "plaintext_secrets"

    @pytest.mark.asyncio
    async def test_plaintext_secret_warns(self) -> None:
        with patch.dict("os.environ", {"OPENAI_API_KEY": "sk-real-test-token"}, clear=True):
            result = await Doctor()._check_plaintext_secrets_hygiene()
            assert result.status == CheckStatus.WARNING
            assert result.name == "plaintext_secrets"
            assert "OPENAI_API_KEY" in result.message
            assert "credential vault" in (result.fix or "")
            assert "op://" in (result.fix or "")
