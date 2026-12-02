"""The file-tool path arguments: one definition of which arguments carry files and which of them are host files.

The read tool batches its files in ``paths`` and accepts a dozen single-path spellings, so a judgement
that looks at ``path`` alone misses almost every call it receives. These tests pin the shared helper
and the approval hash that is built on it.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.artifacts.vault import VAULT_PREFIX
from myrm_agent_harness.core.security.tool_registry import compute_canonical_args_hash
from myrm_agent_harness.core.security.tool_registry.file_args import (
    FILE_ARG_KEYS,
    PATHS_ALIAS_KEYS,
    coerce_path_list,
    file_arg_values,
    host_file_paths,
    is_url,
    names_host_file,
    strip_read_range,
    typed_file_args,
)


@pytest.mark.parametrize("key", FILE_ARG_KEYS)
def test_every_spelling_yields_its_path_as_string_or_list(key: str) -> None:
    assert list(file_arg_values({key: "a.txt"})) == ["a.txt"]
    assert list(file_arg_values({key: ["a.txt", "b.txt"]})) == ["a.txt", "b.txt"]
    assert host_file_paths({key: ["a.txt", "b.txt"]}) == ["a.txt", "b.txt"]


def test_non_string_and_empty_values_are_ignored() -> None:
    args: dict[str, object] = {"paths": ["", 3, None, "ok.txt"], "path": None, "file": 7, "mode": "preview"}
    assert list(file_arg_values(args)) == ["ok.txt"]


@pytest.mark.parametrize("key", FILE_ARG_KEYS)
def test_whitespace_around_a_name_is_part_of_the_name_the_tools_open(key: str) -> None:
    """The tools open the text as sent, so a file named ``" a.txt "`` is judged; the trimmed spelling follows."""
    assert list(file_arg_values({key: " a.txt "})) == [" a.txt ", "a.txt"]
    assert host_file_paths({key: " a.txt "}) == [" a.txt ", "a.txt"]


@pytest.mark.parametrize("key", FILE_ARG_KEYS)
def test_typed_arguments_are_the_text_as_sent_without_its_trimmed_twin(key: str) -> None:
    assert list(typed_file_args({key: [" a.txt ", "b.txt"]})) == [" a.txt ", "b.txt"]


def test_typed_arguments_skip_values_that_are_not_text_and_read_a_json_array_string() -> None:
    args: dict[str, object] = {"paths": ["", 3, None, "ok.txt"], "path": None, "file": '["j.txt"]', "mode": "preview"}

    assert list(typed_file_args(args)) == ["ok.txt", "j.txt"]


@pytest.mark.parametrize("name", [" ", "   ", "\t", "\u00a0", "\u3000"])
def test_a_name_made_only_of_whitespace_is_a_file_name(name: str) -> None:
    assert list(file_arg_values({"paths": [name]})) == [name]
    assert host_file_paths({"paths": [name]}) == [name]


def test_whitespace_before_a_scheme_or_namespace_makes_it_a_file_name() -> None:
    """``http://`` and ``/mcp/`` name a URL and a virtual file only at the start of the text; after a space they are
    names on the host, and the trimmed spelling, which would be one of the two, is not judged."""
    assert host_file_paths({"path": " http://x/.env"}) == [" http://x/.env", " http"]
    assert host_file_paths({"path": " /mcp/a.md"}) == [" /mcp/a.md"]


def test_unrelated_arguments_name_no_file() -> None:
    assert host_file_paths({"pattern": "*.py", "reason": "look at /etc/passwd", "mode": "all"}) == []


def test_read_range_suffix_is_stripped_and_only_the_suffix() -> None:
    assert strip_read_range("src/a.py:10-20") == "src/a.py"
    assert strip_read_range("src/a.py:10-") == "src/a.py"
    assert strip_read_range("src/a:b.py") == "src/a:b.py"
    assert host_file_paths({"paths": ["src/a.py:10-20"]}) == ["src/a.py"]


def test_stripping_a_range_never_converts_its_numbers() -> None:
    """The verdict reads whatever a model sends: a range of ten thousand digits is cut, not parsed into an int."""
    assert strip_read_range("a.py:" + "9" * 10_000 + "-") == "a.py"


def test_the_first_colon_form_is_judged_too() -> None:
    """A path that only looks inside the workspace as a whole is judged by its first-colon form as well."""
    paths = host_file_paths({"paths": ["/etc/hosts:/../../Users/me/ws/x"]})
    assert "/etc/hosts" in paths
    assert "/etc/hosts:/../../Users/me/ws/x" in paths


def test_the_same_path_is_listed_once() -> None:
    assert host_file_paths({"path": "a.txt", "paths": ["a.txt", "a.txt:1-5"]}) == ["a.txt"]


@pytest.mark.parametrize(
    "path",
    [
        "http://example.com/a.txt",
        "HTTPS://example.com/a.txt",
        "ftp://example.com/a.txt",
        "ftps://example.com/a.txt",
        "/mcp/gmail/send_email.md",
        f"{VAULT_PREFIX}0a1b2c:1-50",
    ],
)
def test_urls_and_virtual_namespaces_are_not_host_files(path: str) -> None:
    assert host_file_paths({"paths": [path, "real.txt"]}) == ["real.txt"]
    assert not names_host_file(path) and names_host_file("real.txt")


def test_a_scheme_or_namespace_names_no_host_file_only_at_the_start_of_the_text() -> None:
    assert names_host_file(" http://x/.env") and names_host_file(" /mcp/a.md")


def test_is_url_matches_only_network_schemes() -> None:
    assert is_url("https://example.com") and is_url("FTP://example.com")
    assert not is_url("/tmp/https://x") and not is_url("vault://abc") and not is_url("file:///etc/hosts")


@pytest.mark.parametrize("key", FILE_ARG_KEYS)
def test_approval_hash_differs_per_file_for_every_spelling(key: str) -> None:
    """An allow-always for one file must never match another: the hash covers the path whatever it is called."""
    assert compute_canonical_args_hash("file_read_tool", {key: ["/etc/hosts"]}) != compute_canonical_args_hash(
        "file_read_tool", {key: ["/Users/me/.ssh/id_rsa"]}
    )


def test_approval_hash_ignores_auxiliary_fields_but_not_files() -> None:
    first = compute_canonical_args_hash("file_read_tool", {"paths": ["a.txt"], "reason": "one", "mode": "all"})
    second = compute_canonical_args_hash("file_read_tool", {"paths": ["a.txt"], "reason": "two"})
    assert first == second


def test_glob_approval_hash_covers_the_searched_directory() -> None:
    inside = compute_canonical_args_hash("glob_tool", {"pattern": "*.pem", "path": "certs"})
    outside = compute_canonical_args_hash("glob_tool", {"pattern": "*.pem", "path": "/Users/me/.ssh"})
    assert inside != outside


def test_every_alias_the_read_tool_folds_into_paths_is_a_judged_argument() -> None:
    """A file the tool opens under a name the verdict does not read would never be judged."""
    assert set(PATHS_ALIAS_KEYS) <= set(FILE_ARG_KEYS)


class TestCoercePathList:
    def test_a_list_stays_a_list(self) -> None:
        assert coerce_path_list(["a", "b"]) == ["a", "b"]

    def test_a_json_array_string_becomes_the_array(self) -> None:
        assert coerce_path_list(' ["/etc/hosts", "b.txt:1-5"] ') == ["/etc/hosts", "b.txt:1-5"]

    @pytest.mark.parametrize("text", ["a.txt", "", "[draft].md", '{"paths": ["a"]}', "[1, 2", '"a.txt"', "42", "null"])
    def test_any_other_string_is_one_path(self, text: str) -> None:
        assert coerce_path_list(text) == [text]

    def test_pathologically_nested_text_does_not_crash(self) -> None:
        text = "[" * 100_000
        assert coerce_path_list(text) == [text]

    @pytest.mark.parametrize("value", [None, 7, 1.5, True, {"a": 1}])
    def test_a_non_path_value_is_none(self, value: object) -> None:
        assert coerce_path_list(value) is None


class TestJsonArrayStringArguments:
    @pytest.mark.parametrize("key", FILE_ARG_KEYS)
    def test_every_spelling_reads_the_array_inside(self, key: str) -> None:
        args: dict[str, object] = {key: '["/etc/hosts", "b.txt:1-5"]'}
        assert list(file_arg_values(args)) == ["/etc/hosts", "b.txt:1-5"]
        assert host_file_paths(args) == ["/etc/hosts", "b.txt"]

    def test_whitespace_inside_an_item_is_read_like_whitespace_around_a_path(self) -> None:
        args: dict[str, object] = {"paths": '["/etc/hosts", " b.txt:1-5 "]'}
        assert list(file_arg_values(args)) == ["/etc/hosts", " b.txt:1-5 ", "b.txt:1-5"]
        assert host_file_paths(args) == ["/etc/hosts", " b.txt:1-5 ", " b.txt", "b.txt"]

    def test_the_text_of_the_array_is_not_a_path_itself(self) -> None:
        assert host_file_paths({"paths": '["a.txt"]'}) == ["a.txt"]


class TestExtraKeys:
    """A caller judging an MCP tool names argument keys beyond the file tools' own; ``FILE_ARG_KEYS`` is shared."""

    def test_a_key_outside_the_file_tools_is_not_read_without_naming_it(self) -> None:
        args: dict[str, object] = {"destination": "/etc/hosts", "path": "a.txt"}
        assert list(typed_file_args(args)) == ["a.txt"]
        assert host_file_paths(args) == ["a.txt"]

    def test_every_reader_reads_the_named_keys_after_the_file_tool_keys(self) -> None:
        args: dict[str, object] = {"output_path": "o.txt", "destination": [" /etc/hosts"], "path": "a.txt"}
        extra = ("destination", "output_path")

        assert list(typed_file_args(args, extra_keys=extra)) == ["a.txt", " /etc/hosts", "o.txt"]
        assert list(file_arg_values(args, extra_keys=extra)) == ["a.txt", " /etc/hosts", "/etc/hosts", "o.txt"]
        assert host_file_paths(args, extra_keys=extra) == ["a.txt", " /etc/hosts", "/etc/hosts", "o.txt"]

    def test_the_shared_key_tuple_is_not_widened_by_a_caller(self) -> None:
        before = FILE_ARG_KEYS
        host_file_paths({"destination": "x"}, extra_keys=("destination",))
        assert FILE_ARG_KEYS is before
        assert "destination" not in FILE_ARG_KEYS

    def test_a_virtual_namespace_under_an_extra_key_is_no_host_file(self) -> None:
        args: dict[str, object] = {"destination": ["vault://notes/a", "https://example.com/x", "/etc/hosts"]}
        assert host_file_paths(args, extra_keys=("destination",)) == ["/etc/hosts"]


class TestHostFilePathsOrderAndCost:
    def test_a_path_named_twice_is_returned_once_at_its_first_place(self) -> None:
        args: dict[str, object] = {"paths": ["b.txt", "a.txt", "b.txt:3-4", "a.txt"], "path": "b.txt"}
        assert host_file_paths(args) == ["b.txt", "a.txt"]

    def test_the_cost_does_not_grow_with_the_square_of_the_count(self) -> None:
        """A script's request carries up to 10 MiB of arguments; a list scan per entry took minutes at that size."""
        import time

        args: dict[str, object] = {"destination": [f"dir/file_{i}.txt" for i in range(20_000)]}
        started = time.process_time()
        paths = host_file_paths(args, extra_keys=("destination",))

        assert len(paths) == 20_000
        assert time.process_time() - started < 1.0
