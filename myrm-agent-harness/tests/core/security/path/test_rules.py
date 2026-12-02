"""Protected-path policy — sensitive, instruction and evidence path rules.

Mirrors `core.security.path.rules`.
"""

import errno
from collections.abc import Callable
from pathlib import Path

import pytest

from myrm_agent_harness.core.security.path import (
    EXECUTABLE_GIT_METADATA,
    SENSITIVE_FILE_PATTERNS,
    is_evidence_readonly_file,
    is_executable_git_metadata_file,
    is_protected_instruction_file,
    is_sensitive_file,
)

# One protected path per predicate: the text guard has to hold for each of them.
PROTECTED_BY_PREDICATE = (
    pytest.param(is_sensitive_file, ".env", id="sensitive"),
    pytest.param(is_protected_instruction_file, "AGENTS.md", id="instruction"),
    pytest.param(is_evidence_readonly_file, "evidence/chart.png", id="evidence"),
    pytest.param(is_executable_git_metadata_file, ".git/hooks/pre-commit", id="git-metadata"),
)


class TestIsSensitiveFile:
    """Test is_sensitive_file() function."""

    def test_ssh_keys(self) -> None:
        assert is_sensitive_file("/home/user/.ssh/id_rsa") is True
        assert is_sensitive_file("id_ed25519") is True

    def test_pem_key_files(self) -> None:
        assert is_sensitive_file("server.pem") is True
        assert is_sensitive_file("/path/to/cert.key") is True
        assert is_sensitive_file("bundle.p12") is True

    def test_env_files(self) -> None:
        assert is_sensitive_file(".env") is True
        assert is_sensitive_file(".env.local") is True
        assert is_sensitive_file("/project/.env.production") is True

    def test_credential_files(self) -> None:
        assert is_sensitive_file("credentials.json") is True
        assert is_sensitive_file("secrets.json") is True

    def test_database_files(self) -> None:
        assert is_sensitive_file("data.db") is True
        assert is_sensitive_file("app.sqlite3") is True

    def test_password_files(self) -> None:
        assert is_sensitive_file("passwd") is True
        assert is_sensitive_file("shadow") is True

    def test_config_encryption_key_and_its_copies(self) -> None:
        for path in (
            ".encryption_key",
            "/home/user/.myrm/.encryption_key",
            "/home/user/.myrm/.ENCRYPTION_KEY",
            "/home/user/.myrm/.encryption_key.bak",
        ):
            assert is_sensitive_file(path) is True, path

    def test_config_encryption_key_pattern_does_not_swallow_neighbours(self) -> None:
        for path in ("encryption_key_notes.md", "/home/user/.myrm/encryption.py", "/home/user/.myrm/.encryption"):
            assert is_sensitive_file(path) is False, path

    def test_covers_the_filename_the_key_loader_writes(self) -> None:
        from myrm_agent_harness.utils.encryption_key import _KEY_FILENAME

        assert is_sensitive_file(f"/home/user/.myrm/{_KEY_FILENAME}") is True

    def test_safe_files(self) -> None:
        assert is_sensitive_file("main.py") is False
        assert is_sensitive_file("README.md") is False
        assert is_sensitive_file("package.json") is False

    def test_aws_credentials(self) -> None:
        assert is_sensitive_file("/home/user/.aws/credentials") is True

    def test_git_config(self) -> None:
        assert is_sensitive_file("/project/.git/config") is True

    def test_case_variants_are_still_sensitive(self) -> None:
        for path in ("KEY.PEM", ".ENV", ".Env", "CREDENTIALS.JSON", "ID_RSA", "APP.DB", "PASSWD", "SHADOW"):
            assert is_sensitive_file(path) is True, path

    def test_case_variants_in_nested_directories(self) -> None:
        assert is_sensitive_file("/home/user/.AWS/Credentials") is True
        assert is_sensitive_file("/project/.GIT/Config") is True


class TestIsEvidenceReadonlyFile:
    """Verify the evidence guard cannot be side-stepped by respelling a directory."""

    def test_lowercase_directories(self) -> None:
        assert is_evidence_readonly_file("evidence/chart.png") is True
        assert is_evidence_readonly_file("user_inputs/notes.pdf") is True

    def test_case_variants_are_still_readonly(self) -> None:
        for path in ("EVIDENCE/chart.png", "Evidence/chart.png", "USER_INPUTS/notes.pdf"):
            assert is_evidence_readonly_file(path) is True, path

    def test_unrelated_paths_are_writable(self) -> None:
        assert is_evidence_readonly_file("outputs/chart.png") is False

    def test_bare_directory_forms_are_readonly(self) -> None:
        """A whole protected directory is protected, not only its contents.

        ``rm -rf evidence`` names the directory itself, so a rule set that only
        spells out descendants would leave the empty-directory form unguarded.
        """
        for path in ("evidence", "user_inputs", ".evidence", "a/b/evidence"):
            assert is_evidence_readonly_file(path) is True, path

    def test_similarly_named_paths_stay_writable(self) -> None:
        for path in ("my-evidence", "evidence_report.md", "src/evidence_handler.py"):
            assert is_evidence_readonly_file(path) is False, path


class TestIsProtectedInstructionFile:
    def test_named_instruction_files(self) -> None:
        for path in ("AGENTS.md", "CLAUDE.md", "SOUL.md", ".cursorrules"):
            assert is_protected_instruction_file(path) is True, path

    def test_directory_scoped_rules_cover_directory_and_contents(self) -> None:
        for path in (
            ".cursor/rules",
            ".cursor/rules/style.md",
            "project/.myrm/rules",
            "project/.myrm/rules/policy.md",
            ".claude/CLAUDE.md",
            ".github/copilot-instructions.md",
        ):
            assert is_protected_instruction_file(path) is True, path

    def test_neighbouring_paths_are_not_protected(self) -> None:
        for path in (
            ".cursor",
            ".myrm",
            ".cursorrules.bak",
            "src/cursor_rules.py",
            ".github/workflows/ci.yml",
        ):
            assert is_protected_instruction_file(path) is False, path

    def test_a_path_that_cannot_be_resolved_is_not_protected_by_its_target(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A link loop cannot be followed to a target, so only the spelling of the path is left to judge."""
        resolve = Path.resolve

        def unresolvable(self: Path, strict: bool = False) -> Path:
            if self.name == "loop.txt":
                raise OSError(errno.ELOOP, "Too many levels of symbolic links")
            return resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", unresolvable)

        assert is_protected_instruction_file("notes/loop.txt") is False


class TestIsExecutableGitMetadataFile:
    def test_hooks_and_config_are_executable_metadata(self) -> None:
        for path in (
            ".git/hooks/pre-commit",
            "repo/.git/config",
            "repo/.git/modules/sub/hooks/pre-push",
            "repo/.git/modules/sub/config",
            "repo/.GIT/Hooks/pre-commit",
        ):
            assert is_executable_git_metadata_file(path) is True, path

    def test_the_rest_of_the_git_directory_is_not(self) -> None:
        for path in (".git/HEAD", "repo/.git/objects/ab/cdef", "src/hooks/pre-commit", "config"):
            assert is_executable_git_metadata_file(path) is False, path


@pytest.mark.parametrize(("predicate", "protected"), PROTECTED_BY_PREDICATE)
class TestWhatTextTheProtectionRulesRead:
    """Blank text names nothing; any other text is read by its names, a line break or a fence in them included.

    ``first line\\n/AGENTS.md`` is ``AGENTS.md`` below a directory whose name holds a line break, a real
    path on POSIX, so the rules protect it as they protect the single-line spelling. Only text longer than
    a path can be is refused by the predicate itself (``test_content_shaped_paths.py``).
    """

    def test_the_protected_path_alone_is_protected(self, predicate: Callable[[str], bool], protected: str) -> None:
        assert predicate(protected) is True

    @pytest.mark.parametrize("text", ["", "   "], ids=["empty", "blank"])
    def test_blank_text_names_nothing(self, predicate: Callable[[str], bool], protected: str, text: str) -> None:
        assert predicate(text.format(path=protected)) is False

    @pytest.mark.parametrize("text", ["first line\n/{path}", "```code```/{path}"], ids=["multiline", "fenced"])
    def test_pasted_looking_text_is_judged_by_the_names_in_it(
        self, predicate: Callable[[str], bool], protected: str, text: str
    ) -> None:
        assert predicate(text.format(path=protected)) is True


class TestSensitiveFilePatterns:
    """Verify SENSITIVE_FILE_PATTERNS tuple integrity."""

    def test_not_empty(self) -> None:
        assert len(SENSITIVE_FILE_PATTERNS) > 0

    def test_all_strings(self) -> None:
        for p in SENSITIVE_FILE_PATTERNS:
            assert isinstance(p, str)


class TestExecutableGitMetadata:
    """EXECUTABLE_GIT_METADATA names what a git client runs, relative to a repository root."""

    def test_config_and_hooks_are_listed(self) -> None:
        assert EXECUTABLE_GIT_METADATA == (".git/config", ".git/hooks")

    def test_entries_are_repo_relative(self) -> None:
        assert all(not entry.startswith("/") and entry.startswith(".git/") for entry in EXECUTABLE_GIT_METADATA)
