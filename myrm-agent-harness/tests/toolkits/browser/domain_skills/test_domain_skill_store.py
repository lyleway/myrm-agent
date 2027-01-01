"""Builtin domain skill store: manifest loading, domain matching, and agent-facing tool metadata."""

from __future__ import annotations

import json
from pathlib import Path

from myrm_agent_harness.toolkits.browser.domain_skills import (
    DomainSkillManifest,
    DomainSkillStore,
    DomainTool,
    get_global_domain_skill_store,
)
from myrm_agent_harness.toolkits.browser.domain_skills.store import _domain_matches, _normalize_hostname


class TestDomainMatching:
    def test_exact_pattern_matches_host(self) -> None:
        assert _domain_matches("x.com", "x.com")

    def test_wildcard_requires_a_subdomain(self) -> None:
        assert _domain_matches("www.x.com", "*.x.com")
        assert not _domain_matches("x.com", "*.x.com")

    def test_suffix_lookalike_does_not_match(self) -> None:
        assert not _domain_matches("evilx.com", "x.com")
        assert not _domain_matches("x.com.evil.net", "*.x.com")

    def test_pattern_is_case_and_trailing_dot_insensitive(self) -> None:
        assert _domain_matches("x.com", "X.COM.")

    def test_hostname_normalization_strips_www_and_trailing_dot(self) -> None:
        assert _normalize_hostname("WWW.X.com.") == "x.com"


class TestBuiltinStore:
    def test_loads_every_builtin_skill(self) -> None:
        ids = {m.id for m in DomainSkillStore().list_skills()}
        assert ids == {"bilibili", "douyin", "x-com", "xiaohongshu"}

    def test_url_resolves_to_its_skill(self) -> None:
        store = DomainSkillStore()
        assert [m.id for m in store.match("https://x.com/home")] == ["x-com"]
        assert [m.id for m in store.match("https://twitter.com/user")] == ["x-com"]
        assert [m.id for m in store.match("https://www.douyin.com/user/MS4wLj")] == ["douyin"]
        assert store.match("https://example.com/") == []

    def test_bare_host_without_scheme_resolves(self) -> None:
        assert [m.id for m in DomainSkillStore().match("x.com/home")] == ["x-com"]

    def test_tool_metadata_comes_from_manifest(self) -> None:
        manifest = DomainSkillStore().match("https://x.com/home")[0]
        tool = manifest.python_tools["get_timeline_posts"]
        assert tool.name == "get_timeline_posts"
        assert "max_posts" in tool.args

    def test_global_accessor_is_a_singleton(self) -> None:
        assert get_global_domain_skill_store() is get_global_domain_skill_store()


class TestParseManifest:
    def test_missing_fields_take_defaults(self, tmp_path: Path) -> None:
        path = tmp_path / "my-skill" / "manifest.json"
        path.parent.mkdir()
        path.write_text(
            json.dumps({"domains": ["example.com"], "python_tools": {"t": {"description": "d"}}}),
            encoding="utf-8",
        )
        manifest = DomainSkillStore._parse_manifest(path)
        assert manifest.id == "my-skill"
        assert manifest.name == "my-skill"
        assert manifest.domains == ("example.com",)
        assert manifest.python_tools["t"] == DomainTool(name="t", description="d")


class TestToolSignatures:
    def test_optional_args_are_marked(self) -> None:
        manifest = DomainSkillManifest(
            id="s",
            name="s",
            domains=("s.com",),
            python_tools={
                "search": DomainTool(name="search", description="", args={"q": {"required": "true"}, "page": {}}),
            },
        )
        assert manifest.tool_signatures() == "search(q, page?)"
