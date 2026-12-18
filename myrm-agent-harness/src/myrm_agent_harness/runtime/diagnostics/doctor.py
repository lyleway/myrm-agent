"""Global Doctor - Concurrent Diagnostics for Myrm Agent Harness.

[INPUT]
- myrm_agent_harness.toolkits.browser.doctor::CheckStatus/DoctorCheckResult/DoctorReport (POS: doctor data models)
- .compliance::ComplianceAuditEngine/ComplianceCheck/ComplianceStatus (POS: six-question compliance audit)
- .doctor_cli::format_styled_report (POS: styled CLI rendering of a doctor report)

[OUTPUT]
- Doctor: concurrent global diagnostic engine (python, dependencies, LLM config, deploy mode, browser suite, and the
  compliance audit when the embedder supplies checks)
- run_global_doctor / format_global_report / main: programmatic and CLI entry points

[POS]
Concurrent diagnostic engine. Async-parallel model for significantly reduced environment check latency.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from functools import lru_cache, partial
from importlib.machinery import ModuleSpec

from myrm_agent_harness.runtime.diagnostics.compliance import (
    ComplianceAuditEngine,
    ComplianceCheck,
    ComplianceStatus,
)
from myrm_agent_harness.toolkits.browser.doctor import (
    CheckStatus,
    DoctorCheckResult,
    DoctorReport,
)

logger = logging.getLogger(__name__)

# Supplies the embedder's compliance evidence at diagnosis time.
type ComplianceCheckProvider = Callable[[], Awaitable[list[ComplianceCheck]]]

REQUIRED_PYTHON_VERSION = (3, 13)


@lru_cache(maxsize=128)
def _cached_find_spec(name: str) -> ModuleSpec | None:
    return importlib.util.find_spec(name)


@lru_cache(maxsize=128)
def _get_module_version(import_name: str) -> str | None:
    try:
        from importlib.metadata import version

        return version(import_name.replace("_", "-"))
    except Exception:
        try:
            mod = __import__(import_name)
            return getattr(mod, "__version__", None)
        except Exception:
            return None


class Doctor:
    """The diagnostic engine managing parallel check execution."""

    def __init__(self, compliance_checks: ComplianceCheckProvider | None = None) -> None:
        """Create the engine.

        The compliance audit only flips a question when a supplied check fails, so a question nobody checked stays
        compliant. Its row therefore appears only when the embedder passes ``compliance_checks``, and it reports
        compliance only when the checks cover every question.
        """
        self._tasks: list[Callable[[], Awaitable[DoctorCheckResult | list[DoctorCheckResult]]]] = []
        self._setup_default_tasks(compliance_checks)

    def _setup_default_tasks(self, compliance_checks: ComplianceCheckProvider | None) -> None:
        self._tasks.extend(
            [
                self._check_python,
                self._check_python_environment_isolation,
                self._check_core_deps,
                self._check_optional_deps,
                self._check_llm_config,
                self._check_deploy_mode,
            ]
        )
        if compliance_checks is not None:
            self._tasks.append(partial(self._check_compliance_state, compliance_checks))
        self._tasks.append(self._check_plaintext_secrets_hygiene)

    async def run(self, include_browser: bool = True, include_llm_test: bool = False) -> DoctorReport:
        """Execute all diagnostics in parallel."""
        # 1. Gather all base results
        pending: list[Awaitable[DoctorCheckResult | list[DoctorCheckResult]]] = [t() for t in self._tasks]

        if include_browser:
            pending.append(self._check_system_resources())
            pending.append(self._check_browser_suite())

        if include_llm_test:
            pending.append(self._check_llm_connectivity())

        # 2. Parallel execution
        raw_results = await asyncio.gather(*pending, return_exceptions=True)

        # 3. Flaten and filter results
        checks: dict[str, DoctorCheckResult] = {}
        for res in raw_results:
            if isinstance(res, BaseException):
                logger.error("Diagnostic task failed: %s", res)
                continue
            if isinstance(res, list):
                for item in res:
                    checks[item.name] = item
            else:
                checks[res.name] = res

        # 4. Generate report summary
        return self._build_report(checks)

    def _build_report(self, checks: dict[str, DoctorCheckResult]) -> DoctorReport:
        ok = sum(1 for c in checks.values() if c.status == CheckStatus.OK)
        warn = sum(1 for c in checks.values() if c.status == CheckStatus.WARNING)
        err = sum(1 for c in checks.values() if c.status == CheckStatus.ERROR)

        summary = f"{ok}/{len(checks)} passed"
        if warn:
            summary += f", {warn} warnings"
        if err:
            summary += f", {err} errors"

        recs = [c.fix for c in checks.values() if c.fix and c.status in (CheckStatus.ERROR, CheckStatus.MISSING)]
        return DoctorReport(
            checks=checks, summary=summary, overall_healthy=(err == 0), recommendations=list(dict.fromkeys(recs))
        )

    async def _check_python(self) -> DoctorCheckResult:
        v = sys.version_info
        v_str = f"{v[0]}.{v[1]}.{v[2]}"
        status = CheckStatus.OK if v[:2] >= REQUIRED_PYTHON_VERSION else CheckStatus.ERROR
        return DoctorCheckResult(
            "python", status, f"Python {v_str}", fix=None if status == CheckStatus.OK else "Update to 3.13+"
        )

    async def _check_python_environment_isolation(self) -> DoctorCheckResult:
        """Scan OS environment for hostile PYTHONPATH / PYTHONHOME pollution."""
        polluting_vars = []
        for var in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
            val = os.environ.get(var)
            if val:
                polluting_vars.append(f"{var}={val[:35]}...")
        if polluting_vars:
            return DoctorCheckResult(
                "python_env_isolation",
                CheckStatus.WARNING,
                f"Global Python environment variables detected ({', '.join(polluting_vars)}) which may contaminate subprocess site-packages or ABI bindings.",
                fix="unset PYTHONPATH PYTHONHOME in shell or remove from environment config",
            )
        return DoctorCheckResult(
            "python_env_isolation",
            CheckStatus.OK,
            "Clean Python runtime environment (No global PYTHONPATH/PYTHONHOME pollution)",
        )

    async def _check_core_deps(self) -> DoctorCheckResult:
        deps = ["langchain_core", "langgraph", "httpx", "pydantic"]
        missing = [d for d in deps if _cached_find_spec(d) is None]
        if missing:
            return DoctorCheckResult("core_deps", CheckStatus.ERROR, f"Missing: {', '.join(missing)}", fix="uv sync")
        return DoctorCheckResult("core_deps", CheckStatus.OK, "Core dependencies OK")

    async def _check_optional_deps(self) -> list[DoctorCheckResult]:
        optionals = [("patchright", "browser"), ("psutil", "monitoring"), ("jieba", "retrieval")]
        results = []
        for mod, extra in optionals:
            spec = _cached_find_spec(mod)
            results.append(
                DoctorCheckResult(
                    f"opt_{mod}",
                    CheckStatus.OK if spec else CheckStatus.WARNING,
                    f"{mod} {'OK' if spec else 'missing'}",
                    fix=None if spec else f"uv sync --extra {extra}",
                )
            )
        return results

    async def _check_llm_config(self) -> DoctorCheckResult:
        m = os.getenv("MYRM_MODEL_NAME")
        k = os.getenv("MYRM_API_KEY")
        if not m or not k:
            return DoctorCheckResult("llm_config", CheckStatus.ERROR, "LLM env vars missing", fix="Set MYRM_API_KEY")
        return DoctorCheckResult("llm_config", CheckStatus.OK, f"LLM Configured ({m})")

    async def _check_deploy_mode(self) -> DoctorCheckResult:
        """Check deployment mode configuration and mode-specific requirements."""
        try:
            deploy_mode = os.getenv("DEPLOY_MODE", "local").lower()
            webui_mode = os.getenv("WEBUI_MODE", "false").lower()
            webui_remote = os.getenv("WEBUI_REMOTE_MODE", "false").lower()

            mode_desc = f"DEPLOY_MODE={deploy_mode}"
            if webui_mode == "true":
                mode_desc += ", WebUI"
                if webui_remote == "true":
                    mode_desc += " Remote"

            if deploy_mode == "sandbox":
                # Sandbox mode: check SANDBOX_API_KEY
                sandbox_key = os.getenv("SANDBOX_API_KEY")
                if not sandbox_key:
                    return DoctorCheckResult(
                        "deploy_mode",
                        CheckStatus.ERROR,
                        f"{mode_desc} — SANDBOX_API_KEY missing",
                        fix="Set SANDBOX_API_KEY for sandbox mode",
                    )
                return DoctorCheckResult("deploy_mode", CheckStatus.OK, mode_desc)

            if webui_remote == "true":
                # WebUI Remote: check SANDBOX_API_KEY for auth
                sandbox_key = os.getenv("SANDBOX_API_KEY")
                if not sandbox_key:
                    return DoctorCheckResult(
                        "deploy_mode",
                        CheckStatus.WARNING,
                        f"{mode_desc} — SANDBOX_API_KEY not set, remote access unsecured",
                        fix="Set SANDBOX_API_KEY to secure remote access",
                    )

            return DoctorCheckResult("deploy_mode", CheckStatus.OK, mode_desc)
        except Exception as e:
            return DoctorCheckResult("deploy_mode", CheckStatus.WARNING, f"Deploy mode check failed: {e}")

    async def _check_llm_connectivity(self) -> DoctorCheckResult:
        """Lightweight HTTP probe to the configured model's endpoint.

        Uses HTTP HEAD instead of an actual LLM call to avoid token consumption and keep the probe under a second.
        """
        try:
            import httpx

            from myrm_agent_harness.infra.tls_compat import create_httpx_client
            from myrm_agent_harness.toolkits.llms.transport import UnsupportedProviderError, resolve_route

            model = os.getenv("MYRM_MODEL_NAME", "")
            if not model:
                return DoctorCheckResult("llm_conn", CheckStatus.ERROR, "No LLM model configured")

            try:
                route = resolve_route(model, api_base=os.getenv("MYRM_BASE_URL") or None)
            except UnsupportedProviderError as e:
                return DoctorCheckResult("llm_conn", CheckStatus.ERROR, f"LLM endpoint unresolved: {e}")
            if not route.base_url:
                return DoctorCheckResult("llm_conn", CheckStatus.ERROR, f"No endpoint known for model '{model}'")
            probe_url = route.base_url.rstrip("/")

            async with create_httpx_client(timeout=5.0) as client:
                try:
                    resp = await client.head(probe_url, follow_redirects=True)
                    # 2xx, 401, 403 all indicate the endpoint is reachable
                    if resp.status_code < 500:
                        return DoctorCheckResult(
                            "llm_conn", CheckStatus.OK, f"LLM endpoint reachable ({probe_url}, HTTP {resp.status_code})"
                        )
                    return DoctorCheckResult(
                        "llm_conn", CheckStatus.WARNING, f"LLM endpoint returned HTTP {resp.status_code}"
                    )
                except httpx.ConnectError as e:
                    return DoctorCheckResult("llm_conn", CheckStatus.ERROR, f"LLM endpoint unreachable: {str(e)[:80]}")
        except Exception as e:
            return DoctorCheckResult("llm_conn", CheckStatus.ERROR, f"LLM probe failed: {str(e)[:100]}")

    async def _check_compliance_state(self, compliance_checks: ComplianceCheckProvider) -> DoctorCheckResult:
        """Verify zero-darkline capability eviction compliance over the checks the embedder supplied."""
        try:
            checks = await compliance_checks()
            report = ComplianceAuditEngine.evaluate_full_compliance(checks)
            if report.status == ComplianceStatus.COMPLIANT:
                evaluated = {question_id for question_id, _, _, _ in checks}
                unevaluated = [question for question in report.questions if question not in evaluated]
                if unevaluated:
                    return DoctorCheckResult(
                        "compliance_audit",
                        CheckStatus.WARNING,
                        f"Compliance audit evaluated {len(report.questions) - len(unevaluated)} of "
                        f"{len(report.questions)} questions, not evaluated: {', '.join(unevaluated)}",
                        fix="Supply a check for every question that was not evaluated",
                    )
                return DoctorCheckResult(
                    "compliance_audit",
                    CheckStatus.OK,
                    f"Zero-darkline eviction compliant (all {len(report.questions)} questions evaluated by "
                    f"{len(checks)} checks, Score: {report.compliance_score}/100)",
                )
            elif report.status == ComplianceStatus.WARNING:
                return DoctorCheckResult(
                    "compliance_audit",
                    CheckStatus.WARNING,
                    f"Compliance warning: {len(report.violations)} issues detected (Score: {report.compliance_score})",
                    fix="; ".join(report.remediation_hints[:2]),
                )
            else:
                return DoctorCheckResult(
                    "compliance_audit",
                    CheckStatus.ERROR,
                    f"Capability eviction non-compliant: {len(report.violations)} violations (Score: {report.compliance_score})",
                    fix="; ".join(report.remediation_hints[:2]),
                )
        except Exception as e:
            return DoctorCheckResult(
                "compliance_audit",
                CheckStatus.WARNING,
                f"Compliance self-check skipped: {str(e)[:80]}",
            )

    async def _check_plaintext_secrets_hygiene(self) -> DoctorCheckResult:
        """Warn about plaintext LLM API keys in the process environment."""
        sensitive_env_keys = [k for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY") if os.getenv(k)]
        if sensitive_env_keys:
            return DoctorCheckResult(
                "plaintext_secrets",
                CheckStatus.WARNING,
                f"Plaintext secrets detected in process environment: {', '.join(sensitive_env_keys)}",
                fix=(
                    "Keep the keys in the encrypted credential vault, or set them as op://, bw:// or bws:// references "
                    "that the local 1Password or Bitwarden CLI resolves."
                ),
            )
        return DoctorCheckResult(
            "plaintext_secrets",
            CheckStatus.OK,
            "No plaintext API keys found in default environment.",
        )

    async def _check_system_resources(self) -> list[DoctorCheckResult]:
        from myrm_agent_harness.toolkits.browser.doctor import check_disk, check_memory

        return [check_memory(), check_disk()]

    async def _check_browser_suite(self) -> list[DoctorCheckResult]:
        try:
            from myrm_agent_harness.toolkits.browser.doctor import run_doctor

            rep = await run_doctor(include_launch_test=False)
            return [c for c in rep.checks.values() if c.name not in ("memory", "disk")]
        except Exception as e:
            return [DoctorCheckResult("browser_suite", CheckStatus.WARNING, f"Browser diag failed: {e}")]


def format_global_report(report: DoctorReport) -> str:
    from myrm_agent_harness.runtime.diagnostics.doctor_cli import format_styled_report

    return format_styled_report(report)


async def run_global_doctor(
    *,
    include_browser: bool = True,
    include_llm_test: bool = False,
    compliance_checks: ComplianceCheckProvider | None = None,
) -> DoctorReport:
    """Run every global diagnostic and return the aggregated report."""
    return await Doctor(compliance_checks).run(include_browser=include_browser, include_llm_test=include_llm_test)


async def _async_main() -> int:
    rep = await Doctor().run(include_llm_test="--test-llm" in sys.argv)
    from myrm_agent_harness.runtime.diagnostics.doctor_cli import format_styled_report

    print(format_styled_report(rep))
    return 0 if rep.overall_healthy else 1


def main() -> int:
    return asyncio.run(_async_main())


if __name__ == "__main__":
    sys.exit(main())
