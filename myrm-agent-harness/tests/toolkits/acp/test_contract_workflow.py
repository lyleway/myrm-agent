"""The contract workflow runs every real-binary test there is and installs every agent the registry knows.

The real binaries are the contract of the delegation runtime, and a real-binary test that no job runs proves nothing:
it skips on every machine that has no CLI. These hold the workflow to what is on disk and in the registry, so a test
added without being wired in, an agent added without its binary, and an agent added without a real turn run against it
fail here, before a green run can pass for coverage it does not have.

What an agent needs of the workflow is read from its contract: an agent reached through an adapter needs the adapter's
executable and package too, at the version the contract pins, and an agent whose contract names a floor needs its floor
job. No registered agent has the first shape yet, so ``ADAPTER_ENGINE`` stands in for it: wired in by hand it is
covered, and each piece taken away from it is named.
"""

from __future__ import annotations

import ast
import copy
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
import yaml

from myrm_agent_harness.toolkits.acp.drivers import DriverSpec, all_drivers
from tests.toolkits.acp.adapter_engine import ADAPTER_ENGINE
from tests.toolkits.acp.cli_contract import agent_binaries

_HARNESS = Path(__file__).resolve().parents[3]
_WORKFLOWS = _HARNESS.parent / ".github" / "workflows"
_CONTRACT = _WORKFLOWS / "harness-cli-contract.yml"
_FLOOR = _WORKFLOWS / "harness-cli-floor.yml"
_ACP_TESTS = Path(__file__).parent

pytestmark = pytest.mark.skipif(
    not _WORKFLOWS.is_dir(), reason="the harness is checked out without the workflows of its repository"
)

Jobs = dict[str, dict[str, object]]

# For each agent of the registry, the real-binary test that runs a turn of it through the runtime built for it. An agent
# is admitted to the registry with a line here, which names a test that exists and that the workflow runs.
_REAL_TURNS = {
    "claude": "runtime/cli/test_real_claude_turn_end.py",
    "codex": "runtime/codex/test_real_codex_app_server.py",
    "gemini": "runtime/acp/test_real_acp_session_continuity.py",
    "kimi": "runtime/acp/test_real_acp_session_continuity.py",
    "opencode": "runtime/acp/test_real_acp_session_continuity.py",
    "pi": "runtime/acp/test_real_acp_session_continuity.py",
    "qwen": "runtime/acp/test_real_acp_session_continuity.py",
}

# The jobs that install every agent of the registry, and whether each runs the agent through its adapter: the contract
# job does and so needs the adapter's executable and package too; the terminal login starts the agent's own CLI alone.
_INSTALLING_JOBS = {"contract": True, "terminal-login": False}
_VERSION_LOOP = re.compile(r"for cli in ([^;]+);")


def _jobs() -> Jobs:
    """The jobs of the contract workflow and of the floor workflow it calls."""
    jobs: Jobs = {}
    for path in (_CONTRACT, _FLOOR):
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
        assert isinstance(loaded, dict)
        jobs.update(loaded)
    return jobs


def _env(job: Mapping[str, object]) -> dict[str, str]:
    env = job["env"]
    assert isinstance(env, dict)
    return env


def _steps(job: Mapping[str, object]) -> list[dict[str, str]]:
    """The steps of a job; one that calls a reusable workflow has none of its own."""
    steps = job.get("steps", [])
    assert isinstance(steps, list)
    return steps


def _commands(job: Mapping[str, object]) -> list[str]:
    """The shell of a job's steps."""
    return [step["run"] for step in _steps(job) if "run" in step]


def _is_integration_module(path: Path) -> bool:
    """Whether the module marks all its tests ``integration`` (the ones that need a real binary)."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets):
            return "pytest.mark.integration" in ast.unparse(node.value)
    return False


def _required(job: Mapping[str, object]) -> set[str]:
    """The binaries a job fails without (``MYRM_CONTRACT_REQUIRE_CLIS``) instead of skipping their tests."""
    return set(_env(job)["MYRM_CONTRACT_REQUIRE_CLIS"].split(","))


def _installed(job: Mapping[str, object]) -> set[str]:
    """The words of a job's ``npm install`` commands: each package it installs, with the version it names."""
    return {word for command in _commands(job) if "npm install" in command for word in command.split()}


def _shown(job: Mapping[str, object]) -> set[str]:
    """The CLIs whose version a job prints into its summary."""
    return {word for command in _commands(job) for loop in _VERSION_LOOP.findall(command) for word in loop.split()}


def _run_by(job: Mapping[str, object]) -> set[str]:
    """The test files one job names, as paths below the harness."""
    return {word for command in _commands(job) for word in command.split() if word.startswith("tests/toolkits/acp/")}


def _run_by_jobs(jobs: Jobs) -> set[str]:
    """The test files the jobs name, as paths below the harness."""
    return set().union(*(_run_by(job) for job in jobs.values()))


def _packages(spec: DriverSpec) -> tuple[str, ...]:
    """What ``npm install`` is given for each of ``agent_binaries(spec)``: the adapter's package at the pinned version."""
    return (spec.npm_package,) if spec.adapter is None else (spec.npm_package, spec.adapter.install_spec)


def _install_gaps(specs: Sequence[DriverSpec], jobs: Jobs) -> list[str]:
    """What the installing jobs leave out of what each agent needs to be installed, required and shown."""
    gaps: list[str] = []
    for name, through_adapter in _INSTALLING_JOBS.items():
        required, installed, shown = _required(jobs[name]), _installed(jobs[name]), _shown(jobs[name])
        for spec in specs:
            needs = list(zip(agent_binaries(spec), _packages(spec), strict=True))
            for executable, package in needs if through_adapter else needs[:1]:
                if executable not in required:
                    gaps.append(f"{name}: {executable} is not required, so its tests would skip without its binary")
                if package not in installed:
                    gaps.append(f"{name}: {package} is not installed")
            if spec.backend not in shown:
                gaps.append(f"{name}: the version of {spec.backend} is not shown")
    return gaps


def _floor_gaps(specs: Sequence[DriverSpec], jobs: Jobs, real_turns: Mapping[str, str]) -> list[str]:
    """What the floor job of each agent whose contract names a floor lacks."""
    gaps: list[str] = []
    for spec in specs:
        if spec.minimum_version is None:
            continue
        job = jobs.get(f"{spec.backend}-floor")
        if job is None:
            gaps.append(f"{spec.backend} names a floor in its contract and has no {spec.backend}-floor job")
            continue
        commands = " ".join(_commands(job))
        # An agent reached through an adapter reports the adapter's version, so that is the one its floor holds.
        floored = spec.npm_package if spec.adapter is None else spec.adapter.package
        if _required(job) != set(agent_binaries(spec)):
            gaps.append(f"{spec.backend}-floor does not require exactly the binaries {spec.backend} needs")
        if "minimum_version" not in commands:
            gaps.append(f"the floor of {spec.backend} is not read from the registry")
        if f"{floored}@" not in commands:
            gaps.append(f"{floored} is not installed at the version that was read")
        if spec.npm_package not in commands:
            gaps.append(f"{spec.npm_package} is not installed beside it")
        if f"tests/toolkits/acp/{real_turns.get(spec.backend)}" not in _run_by(job):
            gaps.append(f"{spec.backend}-floor has no real turn of {spec.backend}")
    return gaps


def _turn_gaps(specs: Sequence[DriverSpec], jobs: Jobs, real_turns: Mapping[str, str]) -> list[str]:
    """Where the real turns are not exactly the registry's agents', or are not a file that the workflow runs."""
    backends = {spec.backend for spec in specs}
    named = _run_by_jobs(jobs)
    gaps = [f"{backend} has no real turn" for backend in sorted(backends - set(real_turns))]
    gaps += [
        f"{backend} has a real turn and is no agent of the registry" for backend in sorted(set(real_turns) - backends)
    ]
    for backend, test in real_turns.items():
        if not (_ACP_TESTS / test).is_file():
            gaps.append(f"the real turn of {backend} is not a file: {test}")
        if f"tests/toolkits/acp/{test}" not in named:
            gaps.append(f"the workflow does not run the real turn of {backend}")
    return gaps


def test_the_workflow_runs_every_real_binary_test_and_only_those() -> None:
    real = {path.relative_to(_HARNESS).as_posix() for path in _ACP_TESTS.rglob("*.py") if _is_integration_module(path)}
    named = _run_by_jobs(_jobs())

    assert real - named == set(), "real-binary tests that no job of the workflow runs"
    assert named - real == set(), "files the workflow runs that are not real-binary tests"


def test_the_jobs_install_require_and_show_the_binary_of_every_agent_of_the_registry() -> None:
    assert _install_gaps(all_drivers(), _jobs()) == []


def test_every_agent_whose_contract_names_a_floor_is_run_at_exactly_that_version() -> None:
    assert _floor_gaps(all_drivers(), _jobs(), _REAL_TURNS) == []


def test_the_contract_workflow_calls_the_floors_so_a_release_gates_on_them() -> None:
    assert _jobs()["floors"]["uses"] == "./.github/workflows/harness-cli-floor.yml"


def test_every_agent_of_the_registry_has_a_real_turn_that_the_workflow_runs() -> None:
    assert _turn_gaps(all_drivers(), _jobs(), _REAL_TURNS) == []


# What follows judges the checks above on an agent with an adapter. Its workflow is written out by hand, so that what
# the checks derive from the contract is held against it and not against itself.
_ADAPTER_SPECS = [*all_drivers(), ADAPTER_ENGINE]
_ADAPTER_TURNS = {**_REAL_TURNS, "relay": "runtime/acp/test_real_acp_session_continuity.py"}
_ADAPTER_FLOOR_JOB: dict[str, object] = {
    "env": {"MYRM_CONTRACT_REQUIRE_CLIS": "relay,relay-acp"},
    "steps": [
        {"run": "version=$(python -c \"print(driver_for('relay').minimum_version)\")"},
        {"run": 'npm install --prefix cli "relay-acp-bridge@${FLOOR}" relay-agent-cli'},
        {"run": "pytest -m integration tests/toolkits/acp/runtime/acp/test_real_acp_session_continuity.py"},
    ],
}


def _edit(job: Mapping[str, object], old: str, new: str) -> None:
    """Replace ``old`` by ``new`` in the one command of ``job`` that holds it."""
    (step,) = (step for step in _steps(job) if old in step.get("run", ""))
    step["run"] = step["run"].replace(old, new)


def _edit_required(job: Mapping[str, object], old: str, new: str) -> None:
    env = _env(job)
    assert old in env["MYRM_CONTRACT_REQUIRE_CLIS"]
    env["MYRM_CONTRACT_REQUIRE_CLIS"] = env["MYRM_CONTRACT_REQUIRE_CLIS"].replace(old, new)


def _adapter_wired() -> Jobs:
    """The workflow with ``ADAPTER_ENGINE`` wired in as its contract asks, the registered agents covered as they are."""
    jobs = copy.deepcopy(_jobs())
    for name, required, packages in (
        ("contract", "relay,relay-acp", "relay-agent-cli relay-acp-bridge@1.2.3"),
        ("terminal-login", "relay", "relay-agent-cli"),
    ):
        _env(jobs[name])["MYRM_CONTRACT_REQUIRE_CLIS"] += f",{required}"
        _edit(jobs[name], "@opencode/cli", f"@opencode/cli {packages}")
        _edit(jobs[name], "opencode pi; do", "opencode pi relay; do")
    jobs["relay-floor"] = copy.deepcopy(_ADAPTER_FLOOR_JOB)
    return jobs


def _adapter_gaps(jobs: Jobs) -> list[str]:
    return [
        *_install_gaps(_ADAPTER_SPECS, jobs),
        *_floor_gaps(_ADAPTER_SPECS, jobs, _ADAPTER_TURNS),
        *_turn_gaps(_ADAPTER_SPECS, jobs, _ADAPTER_TURNS),
    ]


def _without_the_adapter_binary(jobs: Jobs) -> None:
    _edit_required(jobs["contract"], ",relay-acp", "")


def _with_the_adapter_at_no_version(jobs: Jobs) -> None:
    _edit(jobs["contract"], "relay-acp-bridge@1.2.3", "relay-acp-bridge")


def _with_the_adapter_at_another_version(jobs: Jobs) -> None:
    _edit(jobs["contract"], "relay-acp-bridge@1.2.3", "relay-acp-bridge@1.2.2")


def _without_the_agent_in_the_terminal_login(jobs: Jobs) -> None:
    _edit(jobs["terminal-login"], " relay-agent-cli", "")


def _without_the_version_shown(jobs: Jobs) -> None:
    _edit(jobs["contract"], "opencode pi relay; do", "opencode pi; do")


def _without_the_floor_job(jobs: Jobs) -> None:
    del jobs["relay-floor"]


def _with_the_floor_adapter_unversioned(jobs: Jobs) -> None:
    _edit(jobs["relay-floor"], '"relay-acp-bridge@${FLOOR}"', "relay-acp-bridge")


def _with_the_floor_job_not_requiring_the_adapter(jobs: Jobs) -> None:
    _edit_required(jobs["relay-floor"], ",relay-acp", "")


def _with_the_floor_job_lacking_the_agent(jobs: Jobs) -> None:
    _edit(jobs["relay-floor"], " relay-agent-cli", "")


def _with_the_floor_not_read(jobs: Jobs) -> None:
    _edit(jobs["relay-floor"], "minimum_version", "version")


def test_an_agent_with_an_adapter_is_covered_once_wired_in_as_its_contract_asks() -> None:
    assert _adapter_gaps(_adapter_wired()) == []


def test_an_agent_with_an_adapter_added_to_the_registry_alone_is_missing_from_every_job() -> None:
    not_required = "so its tests would skip without its binary"

    assert _adapter_gaps(_jobs()) == [
        f"contract: relay is not required, {not_required}",
        "contract: relay-agent-cli is not installed",
        f"contract: relay-acp is not required, {not_required}",
        "contract: relay-acp-bridge@1.2.3 is not installed",
        "contract: the version of relay is not shown",
        f"terminal-login: relay is not required, {not_required}",
        "terminal-login: relay-agent-cli is not installed",
        "terminal-login: the version of relay is not shown",
        "relay names a floor in its contract and has no relay-floor job",
    ]


@pytest.mark.parametrize(
    ("unwire", "gap"),
    [
        (
            _without_the_adapter_binary,
            "contract: relay-acp is not required, so its tests would skip without its binary",
        ),
        (_with_the_adapter_at_no_version, "contract: relay-acp-bridge@1.2.3 is not installed"),
        (_with_the_adapter_at_another_version, "contract: relay-acp-bridge@1.2.3 is not installed"),
        (_without_the_agent_in_the_terminal_login, "terminal-login: relay-agent-cli is not installed"),
        (_without_the_version_shown, "contract: the version of relay is not shown"),
        (_without_the_floor_job, "relay names a floor in its contract and has no relay-floor job"),
        (_with_the_floor_adapter_unversioned, "relay-acp-bridge is not installed at the version that was read"),
        (
            _with_the_floor_job_not_requiring_the_adapter,
            "relay-floor does not require exactly the binaries relay needs",
        ),
        (_with_the_floor_job_lacking_the_agent, "relay-agent-cli is not installed beside it"),
        (_with_the_floor_not_read, "the floor of relay is not read from the registry"),
    ],
)
def test_a_piece_the_contract_asks_for_an_agent_with_an_adapter_is_named_when_it_is_missing(
    unwire: Callable[[Jobs], None], gap: str
) -> None:
    jobs = _adapter_wired()
    unwire(jobs)

    assert _adapter_gaps(jobs) == [gap]


def test_an_agent_with_an_adapter_and_no_real_turn_is_named() -> None:
    assert _turn_gaps(_ADAPTER_SPECS, _adapter_wired(), _REAL_TURNS) == ["relay has no real turn"]


def test_a_real_turn_of_an_agent_the_registry_does_not_know_is_named() -> None:
    assert _turn_gaps(all_drivers(), _jobs(), _ADAPTER_TURNS) == [
        "relay has a real turn and is no agent of the registry"
    ]
