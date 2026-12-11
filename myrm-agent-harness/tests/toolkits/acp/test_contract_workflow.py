"""The contract workflow runs every real-binary test there is and installs every agent the registry knows.

The real binaries are the contract of the delegation runtime, and a real-binary test that no job runs proves nothing:
it skips on every machine that has no CLI. These hold the workflow to what is on disk and in the registry, so a test
added without being wired in, an agent added without its binary, and an agent added without a real turn run against it
fail here, before a green run can pass for coverage it does not have.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import yaml

from myrm_agent_harness.toolkits.acp.drivers import all_drivers

_HARNESS = Path(__file__).resolve().parents[3]
_WORKFLOWS = _HARNESS.parent / ".github" / "workflows"
_CONTRACT = _WORKFLOWS / "harness-cli-contract.yml"
_FLOOR = _WORKFLOWS / "harness-cli-floor.yml"
_ACP_TESTS = Path(__file__).parent

pytestmark = pytest.mark.skipif(
    not _WORKFLOWS.is_dir(), reason="the harness is checked out without the workflows of its repository"
)

# For each agent of the registry, the real-binary test that runs a turn of it through the runtime built for it. An agent
# is admitted to the registry with a line here, which names a test that exists and that the workflow runs.
_REAL_TURNS = {
    "claude": "runtime/cli/test_real_claude_turn_end.py",
    "codex": "runtime/codex/test_real_codex_app_server.py",
    "gemini": "runtime/acp/test_real_acp_session_continuity.py",
    "kimi": "runtime/acp/test_real_acp_session_continuity.py",
    "opencode": "runtime/acp/test_real_acp_session_continuity.py",
    "qwen": "runtime/acp/test_real_acp_session_continuity.py",
}


def _jobs() -> dict[str, dict[str, object]]:
    """The jobs of the contract workflow and of the floor workflow it calls."""
    jobs: dict[str, dict[str, object]] = {}
    for path in (_CONTRACT, _FLOOR):
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
        assert isinstance(loaded, dict)
        jobs.update(loaded)
    return jobs


def _commands(job: dict[str, object]) -> list[str]:
    """The shell of a job's steps; a job that calls a reusable workflow has none of its own."""
    steps = job.get("steps", [])
    assert isinstance(steps, list)
    return [str(step["run"]) for step in steps if isinstance(step, dict) and "run" in step]


def _is_integration_module(path: Path) -> bool:
    """Whether the module marks all its tests ``integration`` (the ones that need a real binary)."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets):
            return "pytest.mark.integration" in ast.unparse(node.value)
    return False


def _run_by(job: dict[str, object]) -> set[str]:
    """The test files one job names, as paths below the harness."""
    return {word for command in _commands(job) for word in command.split() if word.startswith("tests/toolkits/acp/")}


def _run_by_the_workflow() -> set[str]:
    """The test files the workflow's jobs name, as paths below the harness."""
    named: set[str] = set()
    for job in _jobs().values():
        named |= _run_by(job)
    return named


def test_the_workflow_runs_every_real_binary_test_and_only_those() -> None:
    real = {path.relative_to(_HARNESS).as_posix() for path in _ACP_TESTS.rglob("*.py") if _is_integration_module(path)}
    named = _run_by_the_workflow()

    assert real - named == set(), "real-binary tests that no job of the workflow runs"
    assert named - real == set(), "files the workflow runs that are not real-binary tests"


@pytest.mark.parametrize("job_name", ["contract", "terminal-login"])
def test_the_jobs_install_and_require_the_binary_of_every_agent_of_the_registry(job_name: str) -> None:
    job = _jobs()[job_name]
    env = job["env"]
    assert isinstance(env, dict)
    required = set(str(env["MYRM_CONTRACT_REQUIRE_CLIS"]).split(","))
    installed = {word for command in _commands(job) if "npm install" in command for word in command.split()}

    for spec in all_drivers():
        assert spec.backend in required, f"{spec.backend} is not required: its tests would skip without its binary"
        assert spec.npm_package in installed, f"{spec.npm_package} is not installed by the contract job"


def test_every_agent_whose_contract_names_a_floor_is_run_at_exactly_that_version() -> None:
    for spec in all_drivers():
        if spec.minimum_version is None:
            continue
        job = _jobs()[f"{spec.backend}-floor"]
        env = job["env"]
        assert isinstance(env, dict)
        commands = " ".join(_commands(job))

        assert env["MYRM_CONTRACT_REQUIRE_CLIS"] == spec.backend, f"{spec.backend} is not the one binary its job needs"
        assert "minimum_version" in commands, f"the floor of {spec.backend} is not read from the registry"
        assert f"{spec.npm_package}@" in commands, f"{spec.backend} is not installed at the version that was read"
        assert f"tests/toolkits/acp/{_REAL_TURNS[spec.backend]}" in _run_by(job), (
            f"{spec.backend} has no real turn there"
        )


def test_the_contract_workflow_calls_the_floors_so_a_release_gates_on_them() -> None:
    assert _jobs()["floors"]["uses"] == "./.github/workflows/harness-cli-floor.yml"


def test_every_agent_of_the_registry_has_a_real_turn_that_the_workflow_runs() -> None:
    assert set(_REAL_TURNS) == {spec.backend for spec in all_drivers()}

    named = _run_by_the_workflow()
    for backend, test in _REAL_TURNS.items():
        assert (_ACP_TESTS / test).is_file(), f"the real turn of {backend} is not a file: {test}"
        assert f"tests/toolkits/acp/{test}" in named, f"the workflow does not run the real turn of {backend}"
