"""Unit tests for how the GitHub skill source reads a repository: SKILL.md descriptions, the file fetch, the request headers and the skill listing behind a link.

[INPUT]
- myrm_agent_harness.agent.skills.market.sources.github

[OUTPUT]
- pytest suite covering the frontmatter description, the SKILL.md fetch, the token header and `analyze_github_url`
  (branch resolution, hidden and tooling directories, mirrored folders, the listing limit, truncated trees and link forms).
  All HTTP is stubbed.

[POS]
myrm-agent-harness/tests/agent/skills/market/test_github_source_reading.py
"""

from __future__ import annotations

import httpx
import pytest
import respx

from myrm_agent_harness.agent.skills.market.sources.github import analyze_github_url


class TestFrontmatterDescription:
    def test_extracts_description_from_frontmatter(self) -> None:
        from myrm_agent_harness.agent.skills.market.sources.github import (
            _extract_description_from_skill_md,
        )

        content = "---\nname: Alpha\ndescription: does alpha things\n---\n# body"
        assert _extract_description_from_skill_md(content) == "does alpha things"

    @pytest.mark.parametrize(
        "content",
        ["no frontmatter at all", "---\nnot: [valid\n---\nbody", ""],
    )
    def test_returns_none_without_usable_frontmatter(self, content: str) -> None:
        from myrm_agent_harness.agent.skills.market.sources.github import (
            _extract_description_from_skill_md,
        )

        assert _extract_description_from_skill_md(content) is None


class TestSkillMarkdownFetch:
    @pytest.mark.asyncio
    async def test_fetches_skill_md(self) -> None:
        from unittest.mock import AsyncMock, MagicMock, patch

        from myrm_agent_harness.agent.skills.market.sources.github import GitHubSkillSource

        resp = MagicMock()
        resp.status_code = 200
        resp.text = "# alpha"
        client = AsyncMock()
        client.get.return_value = resp
        client.__aenter__.return_value = client

        with patch("myrm_agent_harness.agent.skills.market.sources.github.create_httpx_client") as cls:
            cls.return_value = client
            content = await GitHubSkillSource()._fetch_skill_md(
                client, "acme", "tools", "skills/pdf", {"Accept": "raw"}
            )

        assert content == "# alpha"
        assert "skills/pdf/SKILL.md" in client.get.await_args.args[0]

    @pytest.mark.asyncio
    async def test_returns_none_on_non_200(self) -> None:
        from unittest.mock import AsyncMock, MagicMock, patch

        from myrm_agent_harness.agent.skills.market.sources.github import GitHubSkillSource

        resp = MagicMock()
        resp.status_code = 404
        client = AsyncMock()
        client.get.return_value = resp
        client.__aenter__.return_value = client

        with patch("myrm_agent_harness.agent.skills.market.sources.github.create_httpx_client") as cls:
            cls.return_value = client
            content = await GitHubSkillSource()._fetch_skill_md(client, "acme", "tools", None, {"Accept": "raw"})

        assert content is None
        assert client.get.await_args.args[0].endswith("/SKILL.md")


class TestTokenHeader:
    def test_no_token_omits_authorization(self) -> None:
        from myrm_agent_harness.agent.skills.market.sources.github import GitHubSkillSource

        assert "Authorization" not in GitHubSkillSource()._build_headers()

    def test_token_adds_authorization(self) -> None:
        from myrm_agent_harness.agent.skills.market.sources.github import GitHubSkillSource

        headers = GitHubSkillSource(token="t0k3n")._build_headers()
        assert headers["Authorization"] == "token t0k3n"


class TestAnalyzeGitHubUrl:
    @staticmethod
    def _repo_main() -> None:
        respx.get("https://api.github.com/repos/acme/tools").mock(
            return_value=httpx.Response(200, json={"default_branch": "main"})
        )

    @staticmethod
    def _tree(*paths: str, truncated: bool = False, items: object = None) -> httpx.Response:
        if items is not None:
            return httpx.Response(200, json={"tree": items})
        return httpx.Response(
            200,
            json={"truncated": truncated, "tree": [{"path": p, "type": "blob"} for p in paths]},
        )

    @pytest.mark.asyncio
    @respx.mock
    async def test_resolves_default_branch_and_finds_skills(self) -> None:
        respx.get("https://api.github.com/repos/acme/tools").mock(
            return_value=httpx.Response(200, json={"default_branch": "develop"})
        )
        route = respx.get(
            "https://api.github.com/repos/acme/tools/git/trees/develop",
            params={"recursive": "1"},
        ).mock(return_value=self._tree("skills/pdf/SKILL.md", "skills/img/agent.yml", "README.md"))

        refs = await analyze_github_url("acme/tools")

        assert route.called
        assert [r.subdirectory for r in refs] == ["skills/img", "skills/pdf"]
        assert all(r.ref == "develop" for r in refs)

    @pytest.mark.asyncio
    @respx.mock
    async def test_uses_explicit_branch_and_skips_hidden_and_non_blob(self) -> None:
        respx.get("https://api.github.com/repos/acme/tools/git/trees/v2", params={"recursive": "1"}).mock(
            return_value=httpx.Response(
                200,
                json={
                    "tree": [
                        {"path": "skills/pdf/SKILL.md", "type": "blob"},
                        {"path": ".github/SKILL.md", "type": "blob"},
                        {"path": ".hidden", "type": "blob"},
                        {"path": "skills/img/SKILL.md", "type": "tree"},
                    ]
                },
            )
        )
        refs = await analyze_github_url("https://github.com/acme/tools/tree/v2")
        assert [r.subdirectory for r in refs] == ["skills/pdf"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_filters_by_requested_subdirectory(self) -> None:
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=self._tree("skills/pdf/SKILL.md", "other/img/SKILL.md")
        )
        refs = await analyze_github_url("https://github.com/acme/tools/tree/main/skills")
        assert [r.subdirectory for r in refs] == ["skills/pdf"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_root_level_skill_has_no_subdirectory(self) -> None:
        self._repo_main()
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=self._tree("SKILL.md")
        )
        refs = await analyze_github_url("acme/tools")
        assert refs[0].subdirectory is None

    @pytest.mark.asyncio
    @respx.mock
    async def test_rate_limit_on_repo_lookup_raises(self) -> None:
        respx.get("https://api.github.com/repos/acme/tools").mock(return_value=httpx.Response(403))
        with pytest.raises(Exception, match="rate limit exceeded"):
            await analyze_github_url("acme/tools")

    @pytest.mark.asyncio
    @respx.mock
    async def test_rate_limit_on_tree_raises(self) -> None:
        self._repo_main()
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=httpx.Response(403)
        )
        with pytest.raises(Exception, match="rate limit exceeded during tree traversal"):
            await analyze_github_url("acme/tools")

    @pytest.mark.asyncio
    @respx.mock
    async def test_missing_repo_returns_parsed_ref(self) -> None:
        respx.get("https://api.github.com/repos/acme/tools").mock(return_value=httpx.Response(404))
        refs = await analyze_github_url("acme/tools")
        assert [r.skill_id for r in refs] == ["acme/tools"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_tree_error_returns_parsed_ref(self) -> None:
        self._repo_main()
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=httpx.Response(500)
        )
        assert [r.skill_id for r in await analyze_github_url("acme/tools")] == ["acme/tools"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_truncated_tree_returns_parsed_ref(self) -> None:
        self._repo_main()
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=self._tree("skills/pdf/SKILL.md", truncated=True)
        )
        assert [r.skill_id for r in await analyze_github_url("acme/tools")] == ["acme/tools"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_malformed_tree_payload_returns_parsed_ref(self) -> None:
        self._repo_main()
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=self._tree(items="not-a-list")
        )
        assert [r.skill_id for r in await analyze_github_url("acme/tools")] == ["acme/tools"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_no_skills_found_returns_parsed_ref(self) -> None:
        self._repo_main()
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=self._tree("README.md", "docs/guide.md")
        )
        assert [r.skill_id for r in await analyze_github_url("acme/tools")] == ["acme/tools"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_token_is_sent_on_tree_request(self) -> None:
        repo = respx.get("https://api.github.com/repos/acme/tools").mock(
            return_value=httpx.Response(200, json={"default_branch": "main"})
        )
        tree = respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=self._tree("skills/pdf/SKILL.md")
        )

        await analyze_github_url("acme/tools", token="t0k3n")

        assert repo.calls.last.request.headers["Authorization"] == "token t0k3n"
        assert tree.calls.last.request.headers["Authorization"] == "token t0k3n"

    @pytest.mark.asyncio
    @respx.mock
    async def test_rejects_unparseable_url(self) -> None:
        with pytest.raises(ValueError):
            await analyze_github_url("")

    @pytest.mark.asyncio
    @respx.mock
    async def test_host_directory_skills_are_listed_and_tooling_directories_are_not(self) -> None:
        self._repo_main()
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=self._tree(
                ".claude/skills/alpha/SKILL.md",
                ".cursor/skills/beta/skill.md",
                "skills/.curated/gamma/SKILL.md",
                ".github/skills/ci/SKILL.md",
                ".claude/commands/SKILL.md",
            )
        )

        refs = await analyze_github_url("acme/tools")

        assert [r.subdirectory for r in refs] == [
            "skills/.curated/gamma",
            ".cursor/skills/beta",
            ".claude/skills/alpha",
        ]

    @pytest.mark.asyncio
    @respx.mock
    async def test_a_skill_that_host_directories_repeat_is_listed_once_at_its_repository_path(self) -> None:
        self._repo_main()
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=self._tree(
                ".agents/skills/pdf/SKILL.md",
                ".claude/skills/pdf/SKILL.md",
                "plugin/skills/pdf/SKILL.md",
                "skills/xlsx/SKILL.md",
                ".claude/skills/xlsx/SKILL.md",
            )
        )

        refs = await analyze_github_url("acme/tools")

        assert [r.subdirectory for r in refs] == ["plugin/skills/pdf", "skills/xlsx"]

    @pytest.mark.asyncio
    @respx.mock
    async def test_mirrors_do_not_use_up_the_listing_limit(self) -> None:
        self._repo_main()
        mirrors = [f".claude/skills/s{i:03d}/SKILL.md" for i in range(150)]
        originals = [f"skills/s{i:03d}/SKILL.md" for i in range(60)]
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=self._tree(*mirrors, *originals)
        )

        refs = await analyze_github_url("acme/tools")

        assert len(refs) == 100
        assert [r.subdirectory for r in refs[:60]] == [f"skills/s{i:03d}" for i in range(60)]

    @pytest.mark.asyncio
    @respx.mock
    async def test_a_link_to_a_skill_file_lists_its_folder(self) -> None:
        respx.get("https://api.github.com/repos/acme/tools/git/trees/main", params={"recursive": "1"}).mock(
            return_value=self._tree("skills/pdf/SKILL.md", "skills/pdf/run.py", "skills/xlsx/SKILL.md")
        )

        refs = await analyze_github_url("https://github.com/acme/tools/blob/main/skills/pdf/SKILL.md")

        assert [r.subdirectory for r in refs] == ["skills/pdf"]
