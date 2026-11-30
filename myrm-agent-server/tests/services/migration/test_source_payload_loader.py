"""Tests for competitor payload loader and end-to-end dry-run integration."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

import pytest

from app.services.memory.imports.import_adapters import build_memory_import_dry_run
from app.services.migration.source.source_payload_loader import (
    MIGRATION_UPLOAD_DIR_PREFIX,
    MIGRATION_UPLOAD_TTL_SECONDS,
    MigrationSourceAccessError,
    build_coverage_items,
    is_source_discovery_payload,
    load_source_payload,
    sweep_stale_migration_uploads,
)
from app.services.migration.source.source_payload_split import extract_memory_payload


@pytest.fixture()
def hermes_fixture(tmp_path: Path) -> Path:
    root = tmp_path / ".hermes"
    root.mkdir()
    (root / "SOUL.md").write_text("I am a helpful assistant.", encoding="utf-8")
    memories = root / "memories"
    memories.mkdir()
    (memories / "MEMORY.md").write_text("- User prefers Python\n- Uses VS Code", encoding="utf-8")
    (memories / "USER.md").write_text("- Name: Alice", encoding="utf-8")
    skills = root / "skills" / "deploy"
    skills.mkdir(parents=True)
    (skills / "SKILL.md").write_text("---\nname: deploy\n---\nDeploy skill", encoding="utf-8")
    return root


@pytest.fixture()
def openclaw_fixture(tmp_path: Path) -> Path:
    root = tmp_path / ".openclaw"
    root.mkdir()
    (root / "sessions.json").write_text(
        json.dumps([{"title": "Debug", "summary": "Fixed auth", "created_at": "2024-01-01T00:00:00Z"}]),
        encoding="utf-8",
    )
    (root / "memory.json").write_text(
        json.dumps([{"content": "User prefers dark mode"}]),
        encoding="utf-8",
    )
    workspace = root / "workspace-main"
    workspace.mkdir()
    (workspace / "MEMORY.md").write_text("- Workspace memory bullet", encoding="utf-8")
    (workspace / "SOUL.md").write_text("Be direct.", encoding="utf-8")
    (workspace / "USER.md").write_text("- Role: engineer", encoding="utf-8")
    return root


class TestCompetitorPayloadLoader:
    def test_is_discovery_payload(self) -> None:
        assert is_source_discovery_payload({"competitor": "hermes", "root": "/tmp"})
        assert not is_source_discovery_payload({"soul_md": "hello"})

    def test_load_hermes(self, hermes_fixture: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "app.services.migration.source.source_payload_loader.is_local_mode",
            lambda: True,
        )
        loaded = load_source_payload(
            {"competitor": "hermes", "root": str(hermes_fixture), "files": []},
        )
        assert "soul_md" in loaded
        assert "memory_md" in loaded
        assert isinstance(loaded.get("skills"), list)
        assert len(loaded["skills"]) == 1

    def test_hermes_auth_json_contributes_only_provider_names(
        self, hermes_fixture: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.migration.source.source_payload_loader.is_local_mode",
            lambda: True,
        )
        (hermes_fixture / "auth.json").write_text(
            json.dumps(
                {
                    "credential_pool": {
                        "openai": ["sk-key-1", "sk-key-2"],
                        "anthropic": ["sk-ant-1"],
                    },
                    "credential_pool_strategies": {
                        "openai": "least_used",
                        "anthropic": "round_robin",
                    },
                    "providers": {"nous": {"access_token": "oauth-secret"}},
                }
            ),
            encoding="utf-8",
        )
        loaded = load_source_payload(
            {"competitor": "hermes", "root": str(hermes_fixture), "files": []},
        )

        # The credential store is never imported, so nothing it holds may travel in the payload
        # the review session and the memory adapter receive.
        assert {"hermes_auth", "credential_pool", "credential_pool_strategies"}.isdisjoint(loaded)
        assert loaded["env_keys"] == [
            {"name": "OPENAI_API_KEY", "source": "auth"},
            {"name": "ANTHROPIC_API_KEY", "source": "auth"},
        ]
        serialized = json.dumps([loaded, extract_memory_payload(loaded, include_episodic=True)])
        for secret in ("sk-key-1", "sk-key-2", "sk-ant-1", "oauth-secret"):
            assert secret not in serialized

        coverage = build_coverage_items(loaded)
        assert {"key": "api_keys", "status": "manual", "label": "api_keys_manual"} in coverage
        assert "credential_pool" not in {row["key"] for row in coverage}

    def test_hermes_login_only_auth_json_adds_no_key_names_or_coverage_row(
        self, hermes_fixture: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.migration.source.source_payload_loader.is_local_mode",
            lambda: True,
        )
        (hermes_fixture / "auth.json").write_text(
            json.dumps({"providers": {"nous": {"access_token": "oauth-secret"}}}),
            encoding="utf-8",
        )
        loaded = load_source_payload(
            {"competitor": "hermes", "root": str(hermes_fixture), "files": []},
        )

        assert "hermes_auth" not in loaded
        assert "env_keys" not in loaded
        assert "oauth-secret" not in json.dumps(loaded)
        assert {"api_keys", "credential_pool"}.isdisjoint({row["key"] for row in build_coverage_items(loaded)})

    def test_hermes_key_names_say_whether_the_import_can_read_them(
        self, hermes_fixture: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.migration.source.source_payload_loader.is_local_mode",
            lambda: True,
        )
        (hermes_fixture / ".env").write_text("OPENAI_API_KEY=sk-env\n", encoding="utf-8")
        (hermes_fixture / "auth.json").write_text(
            json.dumps({"credential_pool": {"openai": ["sk-pool"], "anthropic": ["sk-ant-pool"]}}),
            encoding="utf-8",
        )
        loaded = load_source_payload(
            {"competitor": "hermes", "root": str(hermes_fixture), "files": []},
        )
        assert loaded["env_keys"] == [
            {"name": "OPENAI_API_KEY", "source": "env"},
            {"name": "ANTHROPIC_API_KEY", "source": "auth"},
        ]

    def test_load_openclaw(self, openclaw_fixture: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "app.services.migration.source.source_payload_loader.is_local_mode",
            lambda: True,
        )
        loaded = load_source_payload(
            {"competitor": "openclaw", "root": str(openclaw_fixture), "files": []},
        )
        assert isinstance(loaded.get("openclaw_sessions"), list)
        assert "soul_md" in loaded
        assert "user_md" in loaded
        assert "memory_md" in loaded
        assert len(loaded["openclaw_sessions"]) == 1
        assert isinstance(loaded.get("openclaw_memory"), list)
        assert len(loaded["openclaw_memory"]) >= 2

    def test_load_openclaw_merges_workspace_markdown_into_memory(
        self,
        openclaw_fixture: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "app.services.migration.source.source_payload_loader.is_local_mode",
            lambda: True,
        )
        loaded = load_source_payload(
            {"competitor": "openclaw", "root": str(openclaw_fixture), "files": []},
        )
        memory_entries = loaded.get("openclaw_memory")
        assert isinstance(memory_entries, list)
        contents = [str(entry.get("content", "")) for entry in memory_entries if isinstance(entry, dict)]
        assert any("Workspace memory bullet" in item for item in contents)
        assert any("dark mode" in item for item in contents)

    def test_load_claude_skills_and_settings(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        root = tmp_path / ".claude"
        root.mkdir()
        (root / "CLAUDE.md").write_text("Project rules here.", encoding="utf-8")
        (root / "settings.json").write_text('{"model": "claude-sonnet"}', encoding="utf-8")
        skill_dir = root / "skills" / "review"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text("---\nname: review\n---\nReview code", encoding="utf-8")

        monkeypatch.setattr(
            "app.services.migration.source.source_payload_loader.is_local_mode",
            lambda: True,
        )
        loaded = load_source_payload(
            {"competitor": "claude", "root": str(root), "files": []},
        )
        assert loaded.get("claude_md") == "Project rules here."
        assert "semantic" not in loaded
        assert isinstance(loaded.get("claude_settings"), dict)
        skills = loaded.get("skills")
        assert isinstance(skills, list)
        assert len(skills) == 1

    def test_dry_run_from_discovery_payload(
        self,
        hermes_fixture: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "app.services.migration.source.source_payload_loader.is_local_mode",
            lambda: True,
        )
        discovery_payload = {
            "competitor": "hermes",
            "root": str(hermes_fixture),
            "files": [],
        }
        loaded = load_source_payload(discovery_payload)
        result = build_memory_import_dry_run(loaded, "hermes")
        assert result.summary.source == "hermes"
        assert result.summary.mapped_items > 0
        assert result.summary.status in {"ready", "warning"}

    @pytest.mark.parametrize("key", ["sessions", "openclaw_sessions", "pi_sessions"])
    def test_session_lane_lights_up_for_keys_a_loader_fills(self, key: str) -> None:
        rows = build_coverage_items({key: [{"title": "Debug"}]})
        assert "session" in {row["key"] for row in rows}

    @pytest.mark.parametrize("key", ["claude_sessions", "codex_sessions"])
    def test_session_lane_stays_dark_for_keys_no_loader_fills(self, key: str) -> None:
        rows = build_coverage_items({key: [{"title": "Debug"}]})
        assert "session" not in {row["key"] for row in rows}


class TestMigrationUploadHygiene:
    """Expired upload directories are reclaimed; live ones are left alone."""

    @staticmethod
    def _make_upload_dir(*, age_seconds: float) -> Path:
        path = Path(tempfile.mkdtemp(prefix=MIGRATION_UPLOAD_DIR_PREFIX))
        (path / "payload.txt").write_text("data", encoding="utf-8")
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
        return path

    def test_sweep_removes_only_expired_upload_dirs(self) -> None:
        expired = self._make_upload_dir(age_seconds=MIGRATION_UPLOAD_TTL_SECONDS + 60)
        fresh = self._make_upload_dir(age_seconds=60)
        unrelated = Path(tempfile.mkdtemp(prefix="myrm_other_"))
        try:
            removed = sweep_stale_migration_uploads()

            assert removed >= 1
            assert not expired.exists()
            assert fresh.exists()
            assert unrelated.exists()
        finally:
            for path in (expired, fresh, unrelated):
                shutil.rmtree(path, ignore_errors=True)

    def test_sandbox_access_error_is_typed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "app.services.migration.source.source_payload_loader.is_local_mode",
            lambda: False,
        )
        with pytest.raises(MigrationSourceAccessError):
            load_source_payload({"competitor": "hermes", "root": str(tmp_path), "files": []})
