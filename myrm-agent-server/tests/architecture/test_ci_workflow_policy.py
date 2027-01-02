"""Bidirectional CI workflow policy: lean fast push gates, zero push-main waste, and hard release-tag gates.

[INPUT]
- .github/workflows/*.yml, *.yaml: every GitHub Actions workflow in the repository
- tests.support.desktop_release::WORKFLOWS, YamlMapping (POS: shared workflow directory and YAML type alias)

[OUTPUT]
- Exhaustive three-bucket workflow registry (`PUSH_FAST_GATES`, `RELEASE_HEAVY_SUITES`, `RELEASE_AND_OPS`)
- Mechanical guards enforcing fast push-gate budgets, path scoping, non-duplication, ban on push-main/cron heavy
  suites, and hard `workflow_call` `needs:` wiring on `desktop-release.yml` and `harness-publish.yml`

[POS]
Single source of truth for CI governance under `tests/architecture/`. Prevents silent workflow sprawl, heavy Docker
or full-suite jobs leaking onto `push: main`, duplicate gate workflows, and untested tag releases.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
import yaml

from tests.support.desktop_release import WORKFLOWS, YamlMapping

_PATH_FILTERS = frozenset({"paths", "paths-ignore"})

# Daily push-to-main fast gates: high-signal, fast feedback, strictly scoped (except whole-tree security guards).
PUSH_FAST_GATES = frozenset(
    {
        "public-tree-guards.yml",
        "server-architecture.yml",
        "frontend-build.yml",
        "harness-boundary.yml",
        "harness-tool-registry.yml",
        "relay-test.yml",
        "mobile-core-ci.yml",
        "mobile-android-ci.yml",
        "mobile-ios-ci.yml",
    }
)

# Only whole-tree public leak/secret guards may run on push without a path filter.
GLOBAL_PUSH_GATES = frozenset({"public-tree-guards.yml"})

# Native Rust/Gradle/Xcode mobile builds need higher cold-cache timeouts than interpreted gates.
NATIVE_MOBILE_PUSH_GATES = frozenset({"mobile-core-ci.yml", "mobile-android-ci.yml", "mobile-ios-ci.yml"})

# Heavy suites: PR, on-demand workflow_dispatch, and tag-release workflow_call only — never on push to main or cron.
RELEASE_HEAVY_SUITES = frozenset(
    {
        "server-unit-tests.yml",
        "harness-test.yml",
        "docker-smoke.yml",
        "desktop-contracts.yml",
        "desktop-fractal-docs.yml",
        "harness-cli-contract.yml",
        "harness-performance.yml",
        "harness-framework-canary.yml",
        "install-smoke.yml",
        "recommended-skills-pins.yml",
    }
)

# Tag-triggered release orchestrators, manual repair workflows, and helper callable workflows.
RELEASE_AND_OPS = frozenset(
    {
        "desktop-release.yml",
        "desktop-release-repair.yml",
        "harness-publish.yml",
        "harness-cli-floor.yml",
    }
)

# Required release-tag hard gates wired via workflow_call before release publication.
DESKTOP_RELEASE_GATES = frozenset(
    {
        "server-unit-tests.yml",
        "harness-test.yml",
        "desktop-contracts.yml",
        "desktop-fractal-docs.yml",
        "docker-smoke.yml",
        "install-smoke.yml",
    }
)
HARNESS_RELEASE_GATES = frozenset(
    {
        "harness-test.yml",
        "harness-cli-contract.yml",
        "harness-performance.yml",
    }
)

_FORBIDDEN_FAST_GATE_COMMANDS = (
    re.compile(r"\bdocker\s+build\b"),
    re.compile(r"\bdocker\s+compose\b"),
    re.compile(r"\brun_default_tests\.sh\b"),
    re.compile(r"\btest_distribution_packaging\.py\b"),
)
# Relay builds its own tiny Alpine image only when myrm-agent-relay/** changes.
_RELAY_IMAGE_ALLOW = frozenset({"relay-test.yml"})

_FAST_TIMEOUT_MAX_MINUTES = 15
_NATIVE_MOBILE_TIMEOUT_MAX_MINUTES = 45

_Filter = dict[str, list[str]]
_Triggers = dict[str, _Filter | None]


def _load_raw(workflow: str) -> dict[object, object]:
    return cast("dict[object, object]", yaml.safe_load((WORKFLOWS / workflow).read_text(encoding="utf-8")))


def _load(workflow: str) -> YamlMapping:
    return cast("YamlMapping", _load_raw(workflow))


def _triggers(workflow: str) -> _Triggers:
    # YAML 1.1 reads the unquoted key `on:` as boolean True.
    return cast("_Triggers", _load_raw(workflow)[True])


def _jobs(workflow: str) -> dict[str, YamlMapping]:
    return cast("dict[str, YamlMapping]", _load(workflow)["jobs"])


def _scope(triggers: _Triggers, event: str) -> _Filter:
    return {key: value for key, value in (triggers.get(event) or {}).items() if key in _PATH_FILTERS}


def _needs_of(job: YamlMapping) -> set[str]:
    needs = job.get("needs", [])
    if isinstance(needs, str):
        return {needs}
    return set(cast("list[str]", needs))


def _working_dir(doc: YamlMapping, job: YamlMapping, step: YamlMapping) -> str:
    for container in (step, job, doc):
        if "working-directory" in container:
            return str(container["working-directory"])
        defaults = container.get("defaults")
        if isinstance(defaults, dict):
            run_defaults = defaults.get("run")
            if isinstance(run_defaults, dict) and "working-directory" in run_defaults:
                return str(run_defaults["working-directory"])
    return "."


def _discovered_workflows() -> set[str]:
    return {path.name for path in WORKFLOWS.iterdir() if path.suffix in {".yml", ".yaml"}}


def test_every_workflow_is_explicitly_classified() -> None:
    buckets = (PUSH_FAST_GATES, RELEASE_HEAVY_SUITES, RELEASE_AND_OPS)
    for i, first in enumerate(buckets):
        for second in buckets[i + 1 :]:
            assert not (first & second), f"workflow in multiple policy buckets: {sorted(first & second)}"

    classified = PUSH_FAST_GATES | RELEASE_HEAVY_SUITES | RELEASE_AND_OPS
    discovered = _discovered_workflows()
    assert discovered == classified, (
        f"Unclassified workflows: {sorted(discovered - classified)}; "
        f"stale entries: {sorted(classified - discovered)}"
    )


@pytest.mark.parametrize("workflow", sorted(PUSH_FAST_GATES))
def test_push_fast_gates_have_matching_push_main_and_pr_triggers(workflow: str) -> None:
    triggers = _triggers(workflow)
    assert "push" in triggers and "pull_request" in triggers, f"{workflow}: push fast gate needs push + pull_request"
    assert (triggers["push"] or {}).get("branches") == ["main"], f"{workflow}: push trigger must target main"
    assert _scope(triggers, "push") == _scope(triggers, "pull_request"), (
        f"{workflow}: push and pull_request path filters must match"
    )


@pytest.mark.parametrize("workflow", sorted(PUSH_FAST_GATES))
def test_push_fast_gates_enforce_path_scoping_except_global_guards(workflow: str) -> None:
    triggers = _triggers(workflow)
    push_scope = _scope(triggers, "push")
    if workflow in GLOBAL_PUSH_GATES:
        assert not push_scope, f"{workflow}: whole-tree security guard must not take a path filter"
    else:
        paths = push_scope.get("paths") or []
        assert paths, f"{workflow}: push fast gate must declare an explicit paths filter"
        if workflow == "harness-tool-registry.yml":
            assert "myrm-agent-server/app/**/*.py" not in paths and "myrm-agent-server/**" not in paths, (
                "harness-tool-registry.yml must scope server paths to tool/agent/security dirs, not the whole server app"
            )


@pytest.mark.parametrize("workflow", sorted(PUSH_FAST_GATES))
def test_push_fast_gates_enforce_timeout_and_forbid_heavy_commands(workflow: str) -> None:
    max_minutes = (
        _NATIVE_MOBILE_TIMEOUT_MAX_MINUTES if workflow in NATIVE_MOBILE_PUSH_GATES else _FAST_TIMEOUT_MAX_MINUTES
    )
    for job_id, job in _jobs(workflow).items():
        timeout = job.get("timeout-minutes")
        assert isinstance(timeout, int) and 0 < timeout <= max_minutes, (
            f"{workflow}:{job_id}: timeout-minutes={timeout!r} exceeds fast push ceiling ({max_minutes}m)"
        )
        if workflow in _RELAY_IMAGE_ALLOW:
            continue
        for step in cast("list[YamlMapping]", job.get("steps", [])):
            run_cmd = str(step.get("run", ""))
            for pattern in _FORBIDDEN_FAST_GATE_COMMANDS:
                assert not pattern.search(run_cmd), (
                    f"{workflow}:{job_id}: heavy command {pattern.pattern!r} is forbidden in push fast gates"
                )


@pytest.mark.parametrize("workflow", sorted(PUSH_FAST_GATES))
def test_push_fast_gates_do_not_queue_behind_ref_lock(workflow: str) -> None:
    concurrency = cast("dict[str, object]", _load(workflow).get("concurrency") or {})
    group = str(concurrency.get("group", ""))
    cancel = concurrency.get("cancel-in-progress")
    assert group, f"{workflow}: push fast gate must declare a concurrency group"
    assert cancel is True or "github.sha" in group, (
        f"{workflow}: push fast gate must cancel stale runs or group per github.sha (no ref-queue pileup)"
    )


def test_push_fast_gates_do_not_duplicate_fractal_doc_checks() -> None:
    seen: dict[str, str] = {}
    for workflow in sorted(PUSH_FAST_GATES):
        doc = _load(workflow)
        for job in _jobs(workflow).values():
            for step in cast("list[YamlMapping]", job.get("steps", [])):
                run_cmd = str(step.get("run", ""))
                if "check_fractal_docs.py" in run_cmd or "run_architecture_gates.sh" in run_cmd:
                    wdir = _working_dir(doc, job, step)
                    prior = seen.get(wdir)
                    assert prior is None or prior == workflow, (
                        f"duplicate fractal docs gate for working-directory={wdir!r}: {prior} and {workflow}"
                    )
                    seen[wdir] = workflow


def test_server_architecture_owns_fast_startup_and_locked_use_gates() -> None:
    job_ids = set(_jobs("server-architecture.yml"))
    assert {"architecture", "startup-import-gate", "locked-use-pytest"} <= job_ids


@pytest.mark.parametrize("workflow", sorted(RELEASE_HEAVY_SUITES))
def test_release_heavy_suites_never_run_on_push_main_or_schedule(workflow: str) -> None:
    doc = _load(workflow)
    triggers = _triggers(workflow)
    assert "push" not in triggers, f"{workflow}: heavy suite must not run on push to main"
    assert "schedule" not in triggers, f"{workflow}: heavy suite must not run idle cron schedules"
    assert {"pull_request", "workflow_dispatch", "workflow_call"} <= set(triggers), (
        f"{workflow}: heavy suite must expose pull_request, workflow_dispatch, and workflow_call"
    )
    permissions = cast("dict[str, object]", doc.get("permissions") or {})
    assert permissions.get("contents") == "read", f"{workflow}: heavy suite must declare permissions.contents: read"


def _assert_release_calls_and_gates(
    release_workflow: str,
    publish_job_id: str,
    required_workflows: frozenset[str],
) -> None:
    jobs = _jobs(release_workflow)
    publish_needs = _needs_of(jobs[publish_job_id])
    called_by_target: dict[str, str] = {}
    for job_id, job in jobs.items():
        uses = str(job.get("uses", ""))
        if uses.startswith("./.github/workflows/"):
            called_by_target[uses.removeprefix("./.github/workflows/")] = job_id

    for required in sorted(required_workflows):
        caller_job = called_by_target.get(required)
        assert caller_job is not None, f"{release_workflow} must call ./.github/workflows/{required}"
        assert caller_job in publish_needs, (
            f"{release_workflow}:{publish_job_id} must list {caller_job!r} (for {required}) in needs"
        )


def test_desktop_release_hard_gates_on_required_heavy_suites() -> None:
    _assert_release_calls_and_gates("desktop-release.yml", "publish-release", DESKTOP_RELEASE_GATES)


def test_harness_publish_hard_gates_on_required_heavy_suites() -> None:
    _assert_release_calls_and_gates("harness-publish.yml", "validate-wheels", HARNESS_RELEASE_GATES)
