"""The curated shelf of recommended third-party skills: manifest rules, install contract and opt-in guarantee.

[INPUT]
- app.core.skills.marketplace.recommended: `RecommendedSkill`, `load_recommended_skills`, `RecommendedSkillSource`
- assets/recommended_skills.yaml: the shipped manifest
- assets/prebuilt_skills, assets/prebuilt_agents: the first-party skills and templates the shelf must stay apart from

[OUTPUT]
- pytest suite: the shipped manifest is valid and pinned; an entry that is unpinned, off GitHub, path-escaping or
  one-language cannot load; a recommendation yields the install contract of a pinned git install and follows
  Accept-Language; search never lists it; no first-party skill list or template binds a recommended skill

[POS]
Guards the recommended-skills manifest so a bad edit fails in CI instead of on a user's install.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.core.skills.marketplace import recommended as recommended_module
from app.core.skills.marketplace.recommended import (
    MANIFEST_PATH,
    RECOMMENDED_SOURCE,
    RecommendedSkill,
    RecommendedSkillSource,
    load_recommended_skills,
)

_SERVER_ROOT = Path(__file__).resolve().parents[4]
_COMMIT = "f2a50de0df80919bea4a498af1c7d2b38bce5ebf"


def _entry(**changes: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "name": "emil-design-eng",
        "author": "Emil Kowalski",
        "license": "MIT",
        "repository": "https://github.com/emilkowalski/skills",
        "path": "skills/emil-design-eng",
        "commit": _COMMIT,
        "summary": {"zh": "设计工程方法。", "en": "Design engineering."},
    }
    return {**entry, **changes}


def _skill(**changes: object) -> RecommendedSkill:
    return RecommendedSkill.model_validate(_entry(**changes))


class TestShippedManifest:
    def test_every_entry_is_valid_pinned_and_uniquely_named(self) -> None:
        skills = load_recommended_skills(MANIFEST_PATH)

        assert skills
        assert len({skill.name.casefold() for skill in skills}) == len(skills)
        assert all(len(skill.commit) == 40 for skill in skills)

    def test_the_shelf_lists_no_first_party_skill_or_template_binding(self) -> None:
        names = {skill.name.casefold() for skill in load_recommended_skills(MANIFEST_PATH)}
        prebuilt_skills = {path.name.casefold() for path in (_SERVER_ROOT / "assets" / "prebuilt_skills").iterdir()}
        bound: set[str] = set()
        for template in (_SERVER_ROOT / "assets" / "prebuilt_agents").glob("*.yaml"):
            data = yaml.safe_load(template.read_text(encoding="utf-8")) or {}
            for key in ("skill_ids", "prebuilt_skill_ids"):
                bound.update(str(skill_id).casefold() for skill_id in data.get(key) or [])

        assert names.isdisjoint(prebuilt_skills), "a recommended skill reuses the name of a first-party skill"
        assert names.isdisjoint(bound), "an agent template binds a recommended skill, so it would not be opt-in"


class TestEntryRules:
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("commit", "main"),
            ("commit", _COMMIT[:12]),
            ("commit", _COMMIT.upper()),
            ("repository", "https://gitlab.com/emilkowalski/skills"),
            ("repository", "https://github.com/emilkowalski/skills.git/"),
            ("repository", "https://token@github.com/emilkowalski/skills"),
            ("repository", "https://github.com/emilkowalski"),
            ("path", ""),
            ("path", "/skills/emil-design-eng"),
            ("path", "skills/../../etc"),
            ("path", "skills\\emil-design-eng"),
            ("path", "skills//emil-design-eng"),
            ("name", "../escape"),
            ("name", "has space"),
            ("author", " "),
            ("license", "see LICENSE file"),
            ("exclude", ["SKILL.md"]),
            ("exclude", ["skill.md"]),
            ("exclude", ["../outside"]),
            ("exclude", ["/absolute"]),
        ],
    )
    def test_an_unsafe_or_unpinned_entry_cannot_load(self, field: str, value: object) -> None:
        with pytest.raises(ValidationError):
            _skill(**{field: value})

    @pytest.mark.parametrize(
        "summary",
        [
            {"en": "English only."},
            {"zh": "仅中文。"},
            {"zh": "中文。", "en": "English.", "fr": "Français."},
            {"zh": "中文。", "en": "  "},
            {"zh": "两行\n内容", "en": "English."},
            {"zh": "中文。", "en": "x" * 161},
        ],
    )
    def test_a_summary_is_one_short_line_in_exactly_both_languages(self, summary: dict[str, str]) -> None:
        with pytest.raises(ValidationError):
            _skill(summary=summary)

    def test_a_misspelled_key_is_an_error_not_a_silently_missing_setting(self) -> None:
        with pytest.raises(ValidationError):
            _skill(excludes=["tests"])

    def test_an_exclusion_of_a_nested_path_is_allowed(self) -> None:
        assert _skill(exclude=["scripts/tests"]).exclude == ("scripts/tests",)


class TestManifestFile:
    def test_names_must_be_unique_ignoring_case(self, tmp_path: Path) -> None:
        manifest = tmp_path / "recommended.yaml"
        manifest.write_text(yaml.safe_dump({"skills": [_entry(name="Alpha"), _entry(name="alpha")]}), encoding="utf-8")

        with pytest.raises(ValueError, match="unique"):
            load_recommended_skills.__wrapped__(manifest)

    def test_an_unknown_top_level_key_is_rejected(self, tmp_path: Path) -> None:
        manifest = tmp_path / "recommended.yaml"
        manifest.write_text(yaml.safe_dump({"skills": [_entry()], "skillz": []}), encoding="utf-8")

        with pytest.raises(ValueError, match="skillz"):
            load_recommended_skills.__wrapped__(manifest)


class TestInstallContract:
    def test_a_recommendation_is_a_pinned_git_install_of_one_folder(self) -> None:
        result = _skill(exclude=["scripts/tests"]).to_result()

        assert (result.id, result.name, result.source) == ("emil-design-eng", "emil-design-eng", RECOMMENDED_SOURCE)
        assert result.install_method == "git"
        assert result.install_url == "https://github.com/emilkowalski/skills"
        assert result.subdirectory == "skills/emil-design-eng"
        assert result.ref == _COMMIT
        assert result.exclude == ("scripts/tests",)
        assert (result.license, result.author) == ("MIT", "Emil Kowalski")
        assert result.readme_url == "https://github.com/emilkowalski/skills"

    @pytest.mark.parametrize(
        ("accept_language", "expected"),
        [
            ("zh-CN,zh;q=0.9,en;q=0.8", "设计工程方法。"),
            ("en-US,en;q=0.9", "Design engineering."),
            (None, "Design engineering."),
        ],
    )
    def test_the_summary_follows_accept_language(self, accept_language: str | None, expected: str) -> None:
        assert _skill().to_result(accept_language).description == expected


class TestRecommendedSkillSource:
    @pytest.fixture
    def source(self) -> RecommendedSkillSource:
        return RecommendedSkillSource([_skill(), _skill(name="ui-ux-pro-max", path=".claude/skills/ui-ux-pro-max")])

    async def test_search_never_lists_a_recommendation(self, source: RecommendedSkillSource) -> None:
        assert await source.search("design") == []
        assert await source.search("") == []

    async def test_a_recommendation_is_found_by_its_name_ignoring_case(self, source: RecommendedSkillSource) -> None:
        detail = await source.get_detail("UI-UX-Pro-Max")

        assert detail is not None
        assert detail.ref == _COMMIT
        assert detail.subdirectory == ".claude/skills/ui-ux-pro-max"

    async def test_an_unknown_name_has_no_detail(self, source: RecommendedSkillSource) -> None:
        assert await source.get_detail("not-on-the-shelf") is None

    async def test_the_shelf_keeps_manifest_order(self, source: RecommendedSkillSource) -> None:
        assert [r.name for r in await source.results()] == ["emil-design-eng", "ui-ux-pro-max"]

    async def test_the_manifest_is_read_once_and_only_when_first_needed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[Path] = []

        def fake_loader(path: Path) -> tuple[RecommendedSkill, ...]:
            calls.append(path)
            return (_skill(),)

        monkeypatch.setattr(recommended_module, "load_recommended_skills", fake_loader)
        source = RecommendedSkillSource()
        assert calls == []

        await source.results()
        await source.get_detail("emil-design-eng")

        assert calls == [MANIFEST_PATH]

    async def test_a_build_without_the_manifest_has_an_empty_shelf_and_says_so(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        source = RecommendedSkillSource(manifest=tmp_path / "missing.yaml")

        with caplog.at_level("WARNING", logger=recommended_module.__name__):
            assert await source.results() == []
            assert await source.get_detail("emil-design-eng") is None

        assert [record.getMessage() for record in caplog.records].count(
            f"Recommended skills manifest not found: {tmp_path / 'missing.yaml'}; the shelf stays empty"
        ) == 1

    async def test_a_manifest_that_breaks_a_rule_is_not_hidden_behind_an_empty_shelf(self, tmp_path: Path) -> None:
        broken = tmp_path / "recommended_skills.yaml"
        broken.write_text("skills:\n  - name: emil-design-eng\n", encoding="utf-8")

        with pytest.raises(ValidationError):
            await RecommendedSkillSource(manifest=broken).results()
