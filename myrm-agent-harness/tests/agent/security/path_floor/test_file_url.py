"""P1 of the path floor: the one spelling a text is read in, and the ``file:`` URL forms it refuses (PTC repair roadmap R13).

A URL is accepted in one canonical form whose every escape has one meaning; every other form is refused, never rewritten,
because a rewrite would change which file the tool opens. The refused sets below are the spellings two real parsers
(Node's ``fileURLToPath`` and Chromium) and the Python readers disagree on.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.security.path_floor.file_url import FileUrlRefusal, NormalizedText, normalize_path_text
from myrm_agent_harness.agent.security.path_floor.floor import path_floor_refusal
from myrm_agent_harness.agent.security.types import PathPolicy
from tests.support.floor_hits import floor_hit_count

_REFUSED = [
    # Escapes with two readings: a separator, a dot, a percent, a control, a query or fragment mark.
    ("file:///x%2fy/../..", "file_url_escape"),
    ("file:///x%5cy/../..", "file_url_escape"),
    ("file:///%2e%2e/../x", "file_url_escape"),
    ("file:///x%2\tfy/../..", "file_url_escape"),
    ("file:///%252e%252e", "file_url_escape"),
    ("file:///tmp/AGENTS.md%23x", "file_url_escape"),
    ("file:///tmp/AGENTS%0a.md", "file_url_escape"),
    ("file:///tmp/a%00.txt", "file_url_escape"),
    ("file:///ok?/../x", "file_url_reserved_char"),
    ("file:///ok#/../x", "file_url_reserved_char"),
    ("file:///{a,..}/secret/x", "file_url_reserved_char"),
    ("file:///[a-x]/x", "file_url_reserved_char"),
    ("file:///tmp/a\\b", "file_url_form"),
    # A decoded path that the readers strip, or that is not UTF-8.
    ("file:///tmp/AGENTS.md%20", "file_url_edge_space"),
    ("file:///tmp/AGENTS.md%C2%A0", "file_url_edge_space"),
    ("file:///%c0%af", "file_url_not_utf8"),
    # Forms the canonical pattern does not cover: no root, a backslash, a network share, another host, a port.
    ("file:etc/passwd", "file_url_form"),
    ("file:\\etc\\passwd", "file_url_form"),
    ("file:////server/share/x", "file_url_form"),
    ("file://host/x", "file_url_form"),
    ("file://localhost:8080/etc/passwd", "file_url_form"),
    # ``file:`` and a space: Node reads ``file: a/../x`` as ``/x``, a relative-path reader as ``a/../x`` in the workspace.
    ("file: a/../x", "file_url_space_dotdot"),
    ("file: /../x", "file_url_space_dotdot"),
    ("file: a/%2e%2e/x", "file_url_space_dotdot"),
    ("file: a%2f..%2fx", "file_url_space_dotdot"),
    ("file: a\\..\\x", "file_url_space_dotdot"),
]

_ALLOWED = [
    ("file:///tmp/ok.txt", "/tmp/ok.txt"),
    ("file:/tmp/ok.txt", "/tmp/ok.txt"),
    ("file://localhost/tmp/ok.txt", "/tmp/ok.txt"),
    ("FILE:///tmp/ok.txt", "/tmp/ok.txt"),
    ("file:///tmp/a%20b", "/tmp/a b"),
    ("file:///tmp/AGENTS%20.md", "/tmp/AGENTS .md"),
    ("file:///%E4%B8%AD", "/中"),
    ("file:///C:/Users/me/a.txt", "C:/Users/me/a.txt"),
    # What the parser drops is dropped before the URL is read.
    ("fi\nle:///etc/passwd", "/etc/passwd"),
    ("file:///et\tc/passwd", "/etc/passwd"),
    ("\t file:///tmp/ok.txt \n", "/tmp/ok.txt"),
]

_PROSE = [
    "file: README",
    "file: ../x",
    "file: %2e%2e/x",
    "file: ..a/x",
    "see file:///tmp/ok.txt for details",
    "profile:///etc/passwd",
    "docs/file:///x",
    "file",
    "",
]


class TestNormalization:
    @pytest.mark.parametrize(("text", "kind"), _REFUSED)
    def test_every_ambiguous_form_is_refused_under_its_kind(self, text: str, kind: str) -> None:
        assert normalize_path_text(text) == FileUrlRefusal(kind)  # type: ignore[arg-type]

    @pytest.mark.parametrize(("text", "path"), _ALLOWED)
    def test_the_canonical_forms_read_as_the_path_they_name(self, text: str, path: str) -> None:
        assert normalize_path_text(text) == NormalizedText(path, from_file_url=True)

    @pytest.mark.parametrize("text", _PROSE)
    def test_prose_and_other_schemes_are_plain_text_and_only_stripped(self, text: str) -> None:
        assert normalize_path_text(text) == NormalizedText(text.strip())

    def test_a_plain_path_keeps_its_nul_for_the_precheck(self) -> None:
        assert normalize_path_text(" a\x00b ") == NormalizedText("a\x00b")

    def test_a_lone_surrogate_in_a_url_is_not_utf_8(self) -> None:
        assert normalize_path_text("file:///tmp/\ud800") == FileUrlRefusal("file_url_not_utf8")

    def test_a_long_run_of_tabs_before_the_scheme_does_not_hide_the_url(self) -> None:
        assert normalize_path_text("\t" * 300 + "file:///etc/passwd") == NormalizedText("/etc/passwd", True)


class TestFloorCounters:
    """Each refusal and each accepted URL is counted under its own kind, once; a plain path counts nothing."""

    @pytest.mark.parametrize(("text", "kind"), _REFUSED)
    def test_a_refused_form_counts_once_and_is_refused(self, text: str, kind: str) -> None:
        before = floor_hit_count(kind)
        assert path_floor_refusal({"url": text}, PathPolicy(), None) is not None
        assert floor_hit_count(kind) == before + 1

    def test_an_accepted_url_counts_under_its_own_kind(self) -> None:
        before = floor_hit_count("file_url_allowed")
        assert path_floor_refusal({"url": "file:///tmp/a%20b"}, PathPolicy(), None) is None
        assert floor_hit_count("file_url_allowed") == before + 1

    @pytest.mark.parametrize("text", [*_PROSE, "/tmp/plain.txt"])
    def test_prose_and_plain_paths_count_no_url_kind(self, text: str) -> None:
        kinds = ["file_url_allowed", *{kind for _, kind in _REFUSED}]
        before = [floor_hit_count(kind) for kind in kinds]
        path_floor_refusal({"url": text}, PathPolicy(), None)
        assert [floor_hit_count(kind) for kind in kinds] == before


class TestUrlsAreJudgedAsThePathTheyName:
    def test_a_canonical_url_to_a_forbidden_zone_is_refused_like_the_plain_path(self) -> None:
        plain = path_floor_refusal({"path": "/etc/passwd"}, PathPolicy(), None)
        for text in ("file:///etc/passwd", "file:/etc/passwd", "file://localhost/etc/passwd", "fi\nle:///etc/passwd"):
            assert path_floor_refusal({"path": text}, PathPolicy(), None) == plain
        assert plain is not None

    def test_a_canonical_url_to_a_protected_file_is_refused_as_human_only(self) -> None:
        plain = path_floor_refusal({"path": "AGENTS.md"}, PathPolicy(), None)
        assert plain is not None
        assert path_floor_refusal({"path": "file:///tmp/ws/AGENTS.md"}, PathPolicy(), None) == plain

    def test_an_unkeyed_url_is_read_the_same_way(self) -> None:
        assert path_floor_refusal({"note": "file:///etc/passwd"}, PathPolicy(), None) is not None
        assert path_floor_refusal({"note": "file:///x%2fy/../.."}, PathPolicy(), None) is not None
        assert path_floor_refusal({"note": "file:///tmp/ok.txt"}, PathPolicy(), None) is None
