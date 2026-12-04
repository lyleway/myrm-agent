"""Unit tests for the provenance record an install leaves next to a skill (``origin.json``).

[INPUT]
- myrm_agent_harness.agent.skills.market.helpers: `write_origin`, `read_origin`, `ORIGIN_FILENAME`
- myrm_agent_harness.agent.skills.market.installers.base: `SourceRevision`

[OUTPUT]
- pytest suite covering the origin round trip, the optional fields, the repository, commit, ref and folder a revision records,
  the credentials a stored repository URL never keeps, and the tolerant reads of a missing, corrupt or non-object file

[POS]
myrm-agent-harness/tests/agent/skills/market/test_origin_record.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.agent.skills.market.helpers import ORIGIN_FILENAME, read_origin, write_origin
from myrm_agent_harness.agent.skills.market.installers.base import SourceRevision


class TestOrigin:
    def test_round_trip(self, tmp_path: Path) -> None:
        write_origin(tmp_path, source="github", skill_id="acme/pdf", version="1.0.0")
        origin = read_origin(tmp_path)
        assert origin["source"] == "github"
        assert origin["skill_id"] == "acme/pdf"
        assert origin["version"] == "1.0.0"
        assert "installed_at" in origin

    def test_optional_fields_are_omitted_when_absent(self, tmp_path: Path) -> None:
        write_origin(tmp_path, source="github", skill_id="a")
        origin = read_origin(tmp_path)
        assert "parent_plugin" not in origin
        assert "declared_mcp_servers" not in origin

    def test_optional_fields_are_persisted(self, tmp_path: Path) -> None:
        write_origin(
            tmp_path,
            source="github",
            skill_id="a",
            parent_plugin="suite",
            declared_mcp_servers=["fs"],
        )
        origin = read_origin(tmp_path)
        assert origin["parent_plugin"] == "suite"
        assert origin["declared_mcp_servers"] == ["fs"]

    def test_a_revision_records_where_the_files_came_from(self, tmp_path: Path) -> None:
        revision = SourceRevision("https://github.com/acme/tools.git", "a" * 40, "main", "skills/pdf")

        write_origin(tmp_path, source="github", skill_id="acme/tools/skills/pdf", revision=revision)

        origin = read_origin(tmp_path)
        assert origin["repository"] == "https://github.com/acme/tools.git"
        assert origin["commit_sha"] == "a" * 40
        assert origin["ref"] == "main"
        assert origin["subdirectory"] == "skills/pdf"

    def test_a_revision_without_a_commit_or_ref_leaves_them_out(self, tmp_path: Path) -> None:
        write_origin(
            tmp_path, source="github", skill_id="a", revision=SourceRevision("https://x/r.git", None, None, "")
        )

        origin = read_origin(tmp_path)

        assert origin["repository"] == "https://x/r.git"
        assert origin["subdirectory"] == ""
        assert "commit_sha" not in origin
        assert "ref" not in origin

    def test_no_revision_adds_no_repository_fields(self, tmp_path: Path) -> None:
        write_origin(tmp_path, source="github", skill_id="a")

        assert {"repository", "commit_sha", "ref", "subdirectory"}.isdisjoint(read_origin(tmp_path))

    @pytest.mark.parametrize(
        ("url", "stored"),
        [
            ("https://user:secret@github.com/acme/tools.git", "https://github.com/acme/tools.git"),
            ("https://ghp_token@github.com/acme/tools.git", "https://github.com/acme/tools.git"),
            ("file:///srv/repos/tools", "file:///srv/repos/tools"),
        ],
    )
    def test_credentials_in_the_repository_url_are_not_stored(self, tmp_path: Path, url: str, stored: str) -> None:
        write_origin(tmp_path, source="github", skill_id="a", revision=SourceRevision(url, None, None, ""))

        assert read_origin(tmp_path)["repository"] == stored
        assert "secret" not in (tmp_path / ORIGIN_FILENAME).read_text(encoding="utf-8")
        assert "ghp_token" not in (tmp_path / ORIGIN_FILENAME).read_text(encoding="utf-8")

    def test_missing_origin_returns_empty(self, tmp_path: Path) -> None:
        assert read_origin(tmp_path) == {}

    def test_corrupt_origin_returns_empty(self, tmp_path: Path) -> None:
        (tmp_path / ORIGIN_FILENAME).write_text("{not json", encoding="utf-8")
        assert read_origin(tmp_path) == {}

    @pytest.mark.parametrize("content", ["[1, 2]", '"text"', "null", "7"])
    def test_origin_that_is_not_a_json_object_returns_empty(self, tmp_path: Path, content: str) -> None:
        (tmp_path / ORIGIN_FILENAME).write_text(content, encoding="utf-8")
        assert read_origin(tmp_path) == {}

    def test_write_failure_is_swallowed(self, tmp_path: Path) -> None:
        blocked = tmp_path / "blocked"
        blocked.write_text("file", encoding="utf-8")
        write_origin(blocked, source="github", skill_id="a")

    def test_origin_filename_constant(self) -> None:
        assert ORIGIN_FILENAME == "origin.json"
