"""A file a tool opens through a permission that does not look at files is judged as the read it is.

``wiki_ingest_tool`` has the knowledge base's permission, yet a ``source`` spelled like a path is a file it opens and
turns into a document a later query can quote. The engine judges that file as ``file_read`` would: the capability
fence, the rules that name the permission or the file, the path zones and the secret files. The call gets the
strictest verdict of its own permission and of the read, so a standing "allow knowledge writes" does not open the
files a file read is kept from. A URL or a text names no file and keeps the verdict of its permission alone.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.approval_reason import ApprovalReasonCode, CodedReason
from myrm_agent_harness.agent.security.config import parse_security_config
from myrm_agent_harness.agent.security.engine import evaluate_tool_call, merge
from myrm_agent_harness.agent.security.path_rules import ACTION_SEVERITY, check_tool_path_policy
from myrm_agent_harness.agent.security.restrictions import restriction_layer
from myrm_agent_harness.agent.security.types import (
    DEFAULT_RULESET,
    Capability,
    PathPolicy,
    PermissionAction,
    PermissionRule,
    SecurityConfig,
)

ALLOW, ASK, DENY = PermissionAction.ALLOW, PermissionAction.ASK, PermissionAction.DENY

_WORKSPACE = "/Users/me/ws"
_ZONES = PathPolicy(forbidden_paths=frozenset({"/Users/me/.ssh"}), access_roots=())
# Writing to the knowledge base asks nothing, so only the file a call reads can still hold it.
_TRUSTING = merge(DEFAULT_RULESET, (PermissionRule("knowledge_write", "*", ALLOW),))
_CONFIG = SecurityConfig(ruleset=_TRUSTING, path_policy=_ZONES)
POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="links and colons in names are POSIX behaviour")


def _config(*rules: PermissionRule, policy: PathPolicy = _ZONES) -> SecurityConfig:
    return SecurityConfig(ruleset=merge(_TRUSTING, rules), path_policy=policy)


def _ingest(
    source: object,
    config: SecurityConfig = _CONFIG,
    *,
    tool_name: str | None = "wiki_ingest_tool",
    workspace: str = _WORKSPACE,
) -> tuple[PermissionAction, str]:
    args: dict[str, object] = {"source": source}
    return evaluate_tool_call("knowledge_write", args, config, workspace_root=workspace, tool_name=tool_name)


def _read(path: str, config: SecurityConfig) -> PermissionAction:
    args: dict[str, object] = {"paths": [path]}
    return evaluate_tool_call("file_read", args, config, workspace_root=_WORKSPACE, tool_name="file_read_tool")[0]


class TestAPathSourceIsJudgedAsARead:
    @pytest.mark.parametrize("source", ["/Users/me/.ssh/id_rsa", "  /Users/me/.ssh/config  "])
    def test_a_forbidden_folder_is_denied(self, source: str) -> None:
        assert _ingest(source)[0] is DENY

    def test_a_folder_outside_the_zones_asks_with_the_zone_reason(self) -> None:
        action, reason = _ingest("/Users/me/Downloads/bill.pdf")

        assert action is ASK
        assert isinstance(reason, CodedReason)
        assert reason.code is ApprovalReasonCode.PATH_OUTSIDE_ZONES

    def test_a_relative_escape_asks(self) -> None:
        assert _ingest("../skills/off/notes.md")[0] is ASK

    @pytest.mark.parametrize("source", ["notes/a.md", "./b.txt", "/Users/me/ws/c.pdf", "/workspace/d.md", "plan.docx"])
    def test_a_file_in_the_workspace_follows_the_permission_alone(self, source: str) -> None:
        assert _ingest(source) == (ALLOW, "")

    @pytest.mark.parametrize("source", ["./config/.env", "./.env.production", "./certs/a.pem", "/Users/me/ws/b.key"])
    def test_a_secret_file_in_the_workspace_asks(self, source: str) -> None:
        assert _ingest(source)[0] is ASK

    def test_the_permission_still_asks_when_the_file_is_fine(self) -> None:
        assert _ingest("notes/a.md", SecurityConfig(path_policy=_ZONES))[0] is ASK


class TestOnlyAPathSourceIsARead:
    @pytest.mark.parametrize(
        "source",
        [
            "https://example.com/a.md",
            "http://example.com/.env",
            "Meeting notes: ship on Friday",
            "first line\n/Users/me/.ssh/id_rsa",
            "~5% growth",
            "/" + "x" * 300,
            "config/.env",
            "",
            None,
            ["/Users/me/.ssh/id_rsa"],
        ],
        ids=[
            "https",
            "http-env",
            "prose",
            "multi-line",
            "tilde-text",
            "long-text",
            "bare-name",
            "empty",
            "none",
            "list",
        ],
    )
    def test_a_url_or_a_text_keeps_the_verdict_of_its_permission(self, source: object) -> None:
        assert _ingest(source) == (ALLOW, "")

    def test_the_name_given_to_the_document_is_no_file_to_open(self) -> None:
        args: dict[str, object] = {"source": "https://example.com/a.md", "filename": "/Users/me/.ssh/id_rsa"}

        verdict = evaluate_tool_call(
            "knowledge_write", args, _CONFIG, workspace_root=_WORKSPACE, tool_name="wiki_ingest_tool"
        )

        assert verdict == (ALLOW, "")

    @pytest.mark.parametrize("tool_name", ["wiki_apply_tool", "some_other_tool", None])
    def test_another_tool_with_the_same_permission_opens_no_file(self, tool_name: str | None) -> None:
        args: dict[str, object] = {"source": "/Users/me/.ssh/id_rsa", "sources": "/Users/me/.ssh/id_rsa"}

        verdict = evaluate_tool_call("knowledge_write", args, _CONFIG, workspace_root=_WORKSPACE, tool_name=tool_name)

        assert verdict == (ALLOW, "")


class TestTheReadHasTheRulesOfAFileRead:
    def test_a_rule_that_denies_a_kind_of_file_applies(self) -> None:
        config = _config(PermissionRule("file_read", "*.pdf", DENY))

        assert _ingest("docs/a.pdf", config)[0] is DENY
        assert _ingest("docs/a.md", config)[0] is ALLOW

    def test_a_restriction_layer_tightens_the_read_and_nothing_else(self) -> None:
        layer = restriction_layer((PermissionRule("file_read", "*", DENY),))
        config = SecurityConfig(ruleset=_TRUSTING, restrictions=(layer,), path_policy=_ZONES)

        assert _ingest("docs/a.md", config)[0] is DENY
        assert _ingest("https://example.com/a.md", config)[0] is ALLOW

    def test_a_closed_local_filesystem_surface_closes_the_read(self) -> None:
        config = parse_security_config({"capabilityMatrix": {"local_filesystem": "deny", "knowledge_write": "allow"}})
        assert config is not None

        assert _ingest("docs/a.md", config)[0] is DENY
        assert _ingest("https://example.com/a.md", config)[0] is ALLOW
        assert _ingest("just a note", config)[0] is ALLOW

    def test_the_capability_fence_covers_the_read(self) -> None:
        capabilities = frozenset({Capability("knowledge_write", "*")})
        config = SecurityConfig(capabilities=capabilities, ruleset=_TRUSTING, path_policy=_ZONES)

        action, reason = _ingest("docs/a.md", config)

        assert action is DENY
        assert "file_read" in reason
        assert _ingest("https://example.com/a.md", config) == (ALLOW, "")

    @POSIX_ONLY
    def test_a_rule_that_names_a_place_matches_where_the_file_lies(self, tmp_path: Path) -> None:
        private = (tmp_path / "private").resolve()
        private.mkdir()
        workspace = (tmp_path / "ws").resolve()
        workspace.mkdir()
        (workspace / "inbox").symlink_to(private, target_is_directory=True)
        config = _config(PermissionRule("file_read", f"{private}/*", DENY), policy=PathPolicy(access_roots=()))

        assert _ingest("inbox/a.md", config, workspace=str(workspace))[0] is DENY


_POSTURES: dict[str, SecurityConfig] = {
    "default": SecurityConfig(path_policy=_ZONES),
    "trusting": _CONFIG,
    "no-pdf": _config(PermissionRule("file_read", "*.pdf", DENY)),
    "read-ask": _config(PermissionRule("file_read", "*", ASK)),
}


class TestNeverLooserThanTheReadOfTheSameFile:
    @pytest.mark.parametrize("config", list(_POSTURES.values()), ids=list(_POSTURES))
    @pytest.mark.parametrize(
        "path",
        [
            "/Users/me/.ssh/id_rsa",
            "/Users/me/Downloads/a.pdf",
            "notes/a.md",
            "docs/a.pdf",
            "./config/.env",
            "./certs/a.pem",
            "../up/a.md",
            "/etc/hosts",
        ],
    )
    def test_an_ingest_is_held_at_least_as_hard_as_a_read(self, config: SecurityConfig, path: str) -> None:
        assert ACTION_SEVERITY[_ingest(path, config)[0]] >= ACTION_SEVERITY[_read(path, config)]


class TestJudgedOnTheFileTheToolOpens:
    @POSIX_ONLY
    def test_a_name_that_ends_like_a_line_range_is_a_file_of_its_own(self, tmp_path: Path) -> None:
        """A read strips ``:1-5`` and opens ``ok.txt``; ingestion opens the file whose name carries the suffix."""
        vault = (tmp_path / "vault").resolve()
        vault.mkdir()
        (vault / "secret.txt").write_text("s", encoding="utf-8")
        workspace = (tmp_path / "ws").resolve()
        workspace.mkdir()
        (workspace / "ok.txt:1-5").symlink_to(vault / "secret.txt")
        policy = PathPolicy(forbidden_paths=frozenset({str(vault)}), access_roots=())

        assert _ingest("./ok.txt:1-5", _config(policy=policy), workspace=str(workspace))[0] is DENY


class TestTheZoneVerdictOfTheRead:
    @staticmethod
    def _zone(source: str, tool_name: str | None = "wiki_ingest_tool") -> PermissionAction | None:
        args: dict[str, object] = {"source": source}
        verdict = check_tool_path_policy("knowledge_write", args, _CONFIG, _WORKSPACE, tool_name=tool_name)
        return verdict[0] if verdict else None

    def test_names_the_zone_of_the_file(self) -> None:
        assert self._zone("/Users/me/.ssh/id_rsa") is DENY
        assert self._zone("/Users/me/Downloads/a.pdf") is ASK
        assert self._zone("notes/a.md") is ALLOW

    def test_says_nothing_of_a_call_that_reads_no_file(self) -> None:
        assert self._zone("https://example.com/a.md") is None
        assert self._zone("/Users/me/.ssh/id_rsa", tool_name=None) is None
        assert self._zone("/Users/me/.ssh/id_rsa", tool_name="wiki_apply_tool") is None
