"""Edits qualify for a standing rule only when they are plainly inside what the person gave the chat, and nothing else."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from myrm_agent_harness.agent.security.types import PermissionAction, PermissionRule, SecurityConfig
from myrm_agent_harness.toolkits.acp.types import PermissionRequest

from app.services.external_agents.permission_rules import candidate as candidate_module
from app.services.external_agents.permission_rules.candidate import MAX_EDIT_PATHS, RuleCandidate, assess
from tests.support.permission_rule_requests import Tree, edit_request, make_tree


@pytest.fixture(autouse=True)
def _home_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The home folder is never the folder of a rule; keep the real one out of every case."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def tree(tmp_path: Path) -> Tree:
    return make_tree(tmp_path)


@pytest.fixture
def engine_allows_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    """The permission engine loosened to say yes to every write: what is left is this layer's own judgement."""
    monkeypatch.setattr(candidate_module, "evaluate_tool_call", lambda *args, **kwargs: (PermissionAction.ALLOW, ""))


def _assess(
    request: PermissionRequest,
    tree: Tree,
    *,
    roots: tuple[str, ...] | None = None,
    config: SecurityConfig | None = None,
) -> RuleCandidate | None:
    return assess(
        request,
        workspace=str(tree.workspace),
        roots=(str(tree.workspace),) if roots is None else roots,
        security=lambda: config or SecurityConfig(),
    )


def _patch(*changes: tuple[str, str], **extra: object) -> PermissionRequest:
    """An ``edit`` as Codex's app server sends a patch: a list of changes, each of a kind and a path."""
    paths = tuple(path for _, path in changes)
    patch = [{"kind": kind, "path": path, "diff": "@@ -1 +1 @@"} for kind, path in changes]
    return edit_request(*paths, input={"changes": patch, **extra})


def _roots(candidate: RuleCandidate | None) -> tuple[str, ...]:
    assert candidate is not None, "the request should have qualified"
    return candidate.roots


class TestWhatQualifies:
    def test_a_file_in_the_workspace_qualifies_as_edits_in_its_folder(self, tree: Tree) -> None:
        candidate = _assess(edit_request(tree.path("src/app.py")), tree)

        assert candidate is not None
        assert candidate == RuleCandidate("edit", label=str(tree.workspace), roots=(str(tree.workspace),))
        assert candidate.offer() == {"kind": "edit", "label": str(tree.workspace), "ttl_seconds": 8 * 60 * 60}

    def test_a_new_file_in_a_folder_that_does_not_exist_yet_qualifies(self, tree: Tree) -> None:
        assert _roots(_assess(edit_request(tree.path("new/deeper/module.py")), tree)) == (str(tree.workspace),)

    def test_a_path_typed_relative_to_the_workspace_qualifies(self, tree: Tree) -> None:
        assert _roots(_assess(edit_request("src/app.py"), tree)) == (str(tree.workspace),)

    def test_a_few_files_qualify_together(self, tree: Tree) -> None:
        files = [tree.path(f"src/m{index}.py") for index in range(MAX_EDIT_PATHS)]

        assert _roots(_assess(edit_request(*files), tree)) == (str(tree.workspace),)

    @pytest.mark.parametrize(
        "tool_input",
        [
            pytest.param(lambda path: {"file_path": path, "old_string": "a", "new_string": "b"}, id="Edit"),
            pytest.param(lambda path: {"file_path": path, "content": "text"}, id="Write"),
            pytest.param(lambda path: {"file_path": path, "edits": [{"old_string": "a", "new_string": "b"}]}, id="MultiEdit"),
            pytest.param(lambda path: {"notebook_path": path, "new_source": "x = 1"}, id="NotebookEdit"),
            pytest.param(lambda path: {"filePath": path, "oldString": "a", "newString": "b"}, id="opencode edit"),
            pytest.param(lambda path: {"path": path}, id="a write the host performs for the agent"),
            pytest.param(lambda path: {"paths": [path]}, id="a list of paths"),
            pytest.param(
                lambda path: {"changes": [{"kind": "update", "path": path, "diff": "@@"}], "reason": "refactor"}, id="a patch"
            ),
            pytest.param(lambda path: {"changes": [{"kind": "add", "path": path, "diff": "x"}]}, id="a patch that adds"),
        ],
    )
    def test_the_shapes_the_agents_file_tools_send_qualify(
        self, tree: Tree, tool_input: Callable[[str], dict[str, object]]
    ) -> None:
        path = tree.path("src/app.py")

        assert _roots(_assess(edit_request(path, input=tool_input(path)), tree)) == (str(tree.workspace),)

    def test_a_file_in_a_folder_the_chat_was_given_qualifies_for_that_folder(self, tree: Tree) -> None:
        roots = (str(tree.workspace), str(tree.outside))
        config = SecurityConfig.workspace(allowed_roots=roots)

        assert _roots(_assess(edit_request(str(tree.outside / "notes.txt")), tree, roots=roots, config=config)) == (
            str(tree.outside),
        )
        both = edit_request(tree.path("src/app.py"), str(tree.outside / "notes.txt"))
        assert _roots(_assess(both, tree, roots=roots, config=config)) == tuple(sorted(roots))

    def test_a_file_is_judged_against_the_innermost_folder_that_holds_it(self, tree: Tree) -> None:
        inner = tree.workspace / "src"
        roots = (str(tree.workspace), str(inner))

        assert _roots(_assess(edit_request(str(inner / "app.py")), tree, roots=roots)) == (str(inner),)
        assert _roots(_assess(edit_request(tree.path("README.md")), tree, roots=roots)) == (str(tree.workspace),)


_ASKED_BY_THE_ENGINE = [
    ".git/hooks/pre-commit",
    ".git/config",
    ".env",
    ".env.production",
    "AGENTS.md",
    "CLAUDE.md",
    ".cursor/rules/style.mdc",
]

# Written without the engine asking, yet each one makes a later commit, CI run, editor start or install run something.
_RUN_UNASKED = [
    ".github/workflows/ci.yml",
    ".husky/pre-commit",
    ".pre-commit-config.yaml",
    ".npmrc",
    ".vscode/tasks.json",
    ".vscode/settings.json",
    ".vscode/launch.json",
    ".claude/settings.json",
    ".mcp.json",
    ".gitmodules",
    ".gitattributes",
    ".devcontainer/devcontainer.json",
    ".cursor/mcp.json",
    "Makefile",
    "package.json",
    "scripts/run.sh",
]

# Files the engine guards by its own rules; a loosened engine must not turn them into something a rule covers.
_GUARDED = [
    ".git/hooks/pre-commit",
    ".git/config",
    ".env",
    "AGENTS.md",
    "CLAUDE.md",
    "SOUL.md",
    "keys/id_rsa",
    "secrets.json",
    "a\nb/id_rsa",  # a folder named with a line break is still a folder
]


class TestWhatNeverQualifies:
    @pytest.mark.parametrize("relative", _ASKED_BY_THE_ENGINE)
    def test_what_the_engine_asks_about_is_asked_every_time(self, tree: Tree, relative: str) -> None:
        assert _assess(edit_request(tree.path(relative)), tree) is None

    @pytest.mark.parametrize("relative", _RUN_UNASKED)
    def test_what_a_tool_runs_unasked_is_asked_every_time(self, tree: Tree, relative: str) -> None:
        path = tree.path(relative)

        assert _assess(edit_request(path), tree) is None

    @pytest.mark.usefixtures("engine_allows_everything")
    @pytest.mark.parametrize("relative", _GUARDED)
    def test_what_the_engine_guards_stays_guarded_even_when_its_rules_are_loosened(self, tree: Tree, relative: str) -> None:
        assert _assess(edit_request(tree.path(relative)), tree) is None

    @pytest.mark.usefixtures("engine_allows_everything")
    def test_a_link_out_of_the_workspace_is_followed_before_the_file_is_judged(self, tree: Tree) -> None:
        assert _assess(edit_request(tree.path("link/stolen.txt")), tree) is None
        assert _assess(edit_request(tree.path("link/../outside/x.txt")), tree) is None

    @pytest.mark.usefixtures("engine_allows_everything")
    def test_a_path_that_climbs_out_of_the_workspace_is_judged_where_it_lands(self, tree: Tree) -> None:
        assert _assess(edit_request(tree.path("../outside/x.txt")), tree) is None
        assert _assess(edit_request(tree.path("src/../../outside/x.txt")), tree) is None

    @pytest.mark.usefixtures("engine_allows_everything")
    def test_a_file_in_no_folder_the_chat_holds_is_asked_every_time(self, tree: Tree, tmp_path: Path) -> None:
        assert _assess(edit_request(str(tmp_path / "elsewhere.txt")), tree) is None
        assert _assess(edit_request("/etc/hosts"), tree) is None

    def test_a_file_in_a_folder_nobody_granted_is_asked_by_the_engine_itself(self, tree: Tree) -> None:
        assert _assess(edit_request(str(tree.outside / "notes.txt")), tree) is None

    @pytest.mark.usefixtures("engine_allows_everything")
    def test_a_sibling_whose_name_starts_like_the_workspace_is_not_inside_it(self, tree: Tree) -> None:
        sibling = tree.workspace.parent / "ws-backup"
        sibling.mkdir()

        assert _assess(edit_request(str(sibling / "x.txt")), tree) is None

    @pytest.mark.usefixtures("engine_allows_everything")
    def test_more_files_than_a_person_checks_at_a_glance_are_asked_every_time(self, tree: Tree) -> None:
        files = [tree.path(f"src/m{index}.py") for index in range(MAX_EDIT_PATHS + 1)]

        assert _assess(edit_request(*files), tree) is None

    @pytest.mark.usefixtures("engine_allows_everything")
    def test_a_file_hidden_behind_twenty_others_is_never_reached(self, tree: Tree) -> None:
        """The card shows 20 paths; a request past 10 never qualifies, so the 21st path is never one nobody saw."""
        files = [tree.path(f"src/m{index}.py") for index in range(20)] + [str(tree.outside / "21st.txt")]

        assert _assess(edit_request(*files), tree) is None

    def test_one_file_that_does_not_qualify_spoils_the_others(self, tree: Tree) -> None:
        assert _assess(edit_request(tree.path("src/app.py"), tree.path(".github/workflows/ci.yml")), tree) is None

    def test_a_folder_is_not_a_file(self, tree: Tree) -> None:
        assert _assess(edit_request(tree.path("src")), tree) is None

    def test_a_folder_that_is_itself_the_root_is_not_a_file(self, tree: Tree) -> None:
        assert _assess(edit_request(str(tree.workspace)), tree) is None

    def test_a_file_with_an_execute_bit_is_a_program(self, tree: Tree) -> None:
        program = tree.workspace / "tool"
        program.write_text("#!/bin/sh\n", encoding="utf-8")
        program.chmod(0o755)

        assert _assess(edit_request(str(program)), tree) is None

    def test_a_folder_granted_inside_a_hidden_folder_does_not_hide_where_it_sits(self, tree: Tree) -> None:
        workflows = tree.workspace / ".github" / "workflows"
        roots = (str(tree.workspace), str(workflows))

        assert _assess(edit_request(str(workflows / "release.yml")), tree, roots=roots) is None

    @pytest.mark.usefixtures("engine_allows_everything")
    @pytest.mark.parametrize("home", ["workspace", "inside"])
    def test_a_folder_that_holds_the_home_folder_is_too_broad_for_a_rule(
        self, tree: Tree, monkeypatch: pytest.MonkeyPatch, home: str
    ) -> None:
        monkeypatch.setenv("HOME", str(tree.workspace if home == "workspace" else tree.workspace / "src"))

        assert _assess(edit_request(tree.path("README.md")), tree) is None

    @pytest.mark.parametrize("kind", ["delete", "move", "fetch", "read", "other"])
    def test_only_an_edit_is_covered_by_an_edit_rule(self, tree: Tree, kind: str) -> None:
        assert _assess(edit_request(tree.path("src/app.py"), kind=kind), tree) is None

    def test_a_chat_the_engine_would_not_let_write_has_no_rules_for_writing(self, tree: Tree) -> None:
        request = edit_request(tree.path("src/app.py"))
        asking = SecurityConfig(
            ruleset=(PermissionRule("*", "*", PermissionAction.ALLOW), PermissionRule("file_write", "*", PermissionAction.ASK))
        )

        assert _assess(request, tree, config=SecurityConfig.readonly(allowed_roots=(str(tree.workspace),))) is None
        assert _assess(request, tree, config=asking) is None


class TestWhatTheRequestSaysAboutItself:
    def test_a_path_that_names_no_file_is_asked_every_time(self, tree: Tree) -> None:
        assert _assess(edit_request("https://example.com/x.txt", input={"url": "https://example.com/x.txt"}), tree) is None
        assert _assess(edit_request(""), tree) is None

    def test_a_request_with_no_paths_is_asked_every_time(self, tree: Tree) -> None:
        request = replace(edit_request(tree.path("src/app.py")), paths=())

        assert _assess(request, tree) is None

    def test_an_input_that_names_no_file_is_asked_every_time(self, tree: Tree) -> None:
        assert _assess(edit_request(tree.path("src/app.py"), input={}), tree) is None
        assert _assess(edit_request(tree.path("src/app.py"), input={"content": "x = 1"}), tree) is None

    def test_an_input_that_names_another_file_than_the_paths_is_asked_every_time(self, tree: Tree) -> None:
        paths_say = tree.path("src/app.py")
        input_says = tree.path("README.md")

        assert _assess(edit_request(paths_say, input={"file_path": input_says}), tree) is None

    def test_an_input_that_names_a_file_the_paths_do_not_is_asked_every_time(self, tree: Tree) -> None:
        a, b = tree.path("src/app.py"), tree.path("README.md")

        assert _assess(edit_request(a, input={"paths": [a, b]}), tree) is None
        assert _assess(edit_request(a, b, input={"paths": [a]}), tree) is None

    def test_the_same_file_spelled_two_ways_is_the_same_file(self, tree: Tree) -> None:
        absolute = tree.path("src/app.py")

        assert _roots(_assess(edit_request(absolute, input={"file_path": "src/../src/app.py"}), tree))

    @pytest.mark.parametrize("kind", ["delete", "rename", "move", "", "UPDATE"])
    def test_a_patch_that_does_anything_but_add_or_update_is_asked_every_time(self, tree: Tree, kind: str) -> None:
        path = tree.path("src/app.py")

        assert _assess(_patch((kind, path)), tree) is None

    def test_a_patch_that_deletes_one_file_among_edits_is_asked_every_time(self, tree: Tree) -> None:
        keep, drop = tree.path("src/app.py"), tree.path("README.md")

        assert _assess(_patch(("update", keep), ("delete", drop)), tree) is None

    @pytest.mark.parametrize(
        "changes",
        [
            pytest.param("src/app.py", id="a string"),
            pytest.param(["src/app.py"], id="strings"),
            pytest.param([{"kind": "update"}], id="no path"),
            pytest.param([{"kind": "update", "path": ""}], id="empty path"),
            pytest.param([{"kind": "update", "path": 7}], id="path not text"),
            pytest.param([None], id="none"),
        ],
    )
    def test_a_patch_that_is_not_a_list_of_changes_is_asked_every_time(self, tree: Tree, changes: object) -> None:
        path = tree.path("src/app.py")

        assert _assess(edit_request(path, input={"changes": changes}), tree) is None

    @pytest.mark.parametrize(
        "extra",
        [{"grant_root": "/"}, {"grant_root": "/etc"}, {"sandbox": "off"}, {"network_host": "evil.example"}],
    )
    def test_a_patch_that_asks_for_more_than_the_edit_is_asked_every_time(self, tree: Tree, extra: dict[str, object]) -> None:
        assert _assess(_patch(("update", tree.path("src/app.py")), **extra), tree) is None
