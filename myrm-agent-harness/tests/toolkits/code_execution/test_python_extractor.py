"""Tests for python_extractor — pipe-stdin surface, syntax validation and PTC import detection."""

import pytest

from myrm_agent_harness.toolkits.code_execution.python_extractor import (
    _describe_syntax_error,
    _extract_feeder_quoted_payload,
    _extract_feeder_unquoted_payload,
    _scan_quoted,
    detect_ptc_imports,
    extract_cat_py_paths_from_pipe_feeders,
    extract_python_from_pipe_stdin,
    validate_python_syntax,
)


class TestExtractPythonFromPipeStdin:
    def test_printf_pipe_python3(self):
        result = extract_python_from_pipe_stdin('printf "import myrm_tools" | python3')
        assert result == "import myrm_tools"

    def test_echo_skills_pipe_allowed_extraction(self):
        result = extract_python_from_pipe_stdin('echo "from skills.x import y" | python3')
        assert result == "from skills.x import y"

    def test_python_c_not_pipe_stdin_surface(self):
        assert extract_python_from_pipe_stdin('python -c "print(1)"') is None

    def test_pipe_to_grep_not_python_stdin(self):
        assert extract_python_from_pipe_stdin('echo "import myrm_tools" | grep x') is None

    def test_echo_unquoted_pipe_python3(self):
        result = extract_python_from_pipe_stdin("echo import myrm_tools | python3")
        assert result == "import myrm_tools"

    def test_a_feeder_that_holds_no_script_text_yields_nothing(self):
        assert extract_python_from_pipe_stdin("cat data.txt | python3") is None

    def test_echo_and_printf_options_are_not_part_of_the_script(self):
        assert extract_python_from_pipe_stdin("echo -e -n import os | python3") == "import os"
        assert extract_python_from_pipe_stdin("printf -- import os | python3") == "import os"

    @pytest.mark.parametrize("quote", ["'", '"'])
    def test_a_pipe_inside_a_quoted_payload_belongs_to_the_payload(self, quote):
        assert extract_python_from_pipe_stdin(f"printf {quote}x = 1 | 2{quote} | python3") == "x = 1 | 2"

    def test_an_escaped_quote_does_not_end_the_payload_nor_expose_a_pipe_after_it(self):
        assert extract_python_from_pipe_stdin(r'printf "print(\"a | b\")" | python3') == 'print("a | b")'

    @pytest.mark.parametrize(
        "receiver", ['python3 -c "print(1)"', "python3 run.py", "python3 -m json.tool", "pythonista"]
    )
    def test_a_receiver_that_does_not_read_a_script_from_stdin_is_no_surface(self, receiver):
        assert extract_python_from_pipe_stdin(f'echo "import os" | {receiver}') is None


class TestPipeFeederHelpers:
    def test_an_unterminated_quote_yields_what_was_read(self):
        assert _scan_quoted("abc", '"') == "abc"

    def test_an_unterminated_quote_that_read_nothing_yields_nothing(self):
        assert _scan_quoted("", '"') is None

    def test_a_trailing_backslash_is_kept(self):
        assert _scan_quoted("ab\\", '"') == "ab\\"

    def test_a_quote_that_opens_nothing_yields_no_quoted_payload(self):
        assert _extract_feeder_quoted_payload('echo "') is None

    def test_a_quote_opening_the_rest_is_no_unquoted_payload(self):
        assert _extract_feeder_unquoted_payload('echo "x') is None

    def test_a_feeder_that_is_neither_echo_nor_printf_has_no_unquoted_payload(self):
        assert _extract_feeder_unquoted_payload("cat x") is None


class TestExtractCatPyPathsFromPipeFeeders:
    def test_cat_py_pipe_python3(self):
        paths = extract_cat_py_paths_from_pipe_feeders("cat /workspace/run.py | python3")
        assert paths == ["/workspace/run.py"]

    def test_cat_py_pipe_grep_not_extracted(self):
        assert extract_cat_py_paths_from_pipe_feeders("cat run.py | grep x") == []

    def test_python_c_not_cat_pipe_surface(self):
        assert extract_cat_py_paths_from_pipe_feeders('python3 -c "print(1)"') == []

    def test_a_feeder_that_is_not_a_cat_of_a_py_file_is_skipped_and_repeats_collapse(self):
        paths = extract_cat_py_paths_from_pipe_feeders("ls | cat a.py | cat b.py | cat a.py | python3")
        assert paths == ["a.py", "b.py"]


class TestValidatePythonSyntax:
    def test_valid_code_returns_none(self):
        assert validate_python_syntax("print(1)") is None

    def test_top_level_await_syntax_allowed(self):
        code = "res = await fetch_data()\nprint(res)"
        assert validate_python_syntax(code) is None

    def test_top_level_async_for_allowed(self):
        code = "async for item in gen():\n    print(item)"
        assert validate_python_syntax(code) is None

    def test_top_level_async_with_allowed(self):
        code = "async with manager() as val:\n    print(val)"
        assert validate_python_syntax(code) is None

    def test_top_level_await_with_future_annotations_allowed(self):
        code = "from __future__ import annotations\n\nres = await fetch_data()\nprint(res)"
        assert validate_python_syntax(code) is None

    def test_top_level_async_comprehension_allowed(self):
        code = "vals = [i async for i in gen()]\nprint(vals)"
        assert validate_python_syntax(code) is None

    def test_top_level_return_outside_function_still_fails(self):
        code = "return 42"
        error = validate_python_syntax(code)
        assert error is not None
        assert "SyntaxError" in error

    def test_top_level_return_after_an_await_is_refused_like_one_before_it(self):
        after = validate_python_syntax("x = await fetch()\nreturn x")
        before = validate_python_syntax("return 1\nx = await fetch()")
        assert after is not None
        assert "'return' outside function" in after
        assert before is not None
        assert "'return' outside function" in before

    def test_top_level_await_with_actual_syntax_error_still_fails(self):
        code = "res = await fetch_data(\nprint(res)"
        error = validate_python_syntax(code)
        assert error is not None
        assert "SyntaxError" in error

    def test_invalid_code_returns_error_message(self):
        error = validate_python_syntax("def broken(")
        assert error is not None
        assert "SyntaxError" in error

    def test_invalid_code_includes_line_number(self):
        error = validate_python_syntax("x = \n def bad(")
        assert error is not None
        assert "line" in error

    def test_error_names_the_line_the_column_and_the_text_of_that_line(self):
        error = validate_python_syntax("import os\nvalue = (1, 2\nprint(value)\n")
        assert error == "SyntaxError: '(' was never closed, line 2, column 9: `value = (1, 2`"

    def test_indentation_of_the_line_is_kept_in_the_text(self):
        error = validate_python_syntax("def f():\n    return 1\n  x = 2\n")
        assert error is not None
        assert error.endswith(": `  x = 2`")

    def test_a_long_line_is_windowed_around_the_column(self):
        error = validate_python_syntax("y = [" + ", ".join(str(i) for i in range(100)) + " $ ]\n")
        assert error is not None
        assert "column 395" in error  # the `$` is far beyond the first 160 characters
        assert "99 $ ]`" in error
        assert error.split(": `", 1)[1].startswith("...")
        assert len(error) < 300

    def test_a_long_line_with_the_error_at_its_start_is_cut_at_the_end(self):
        error = validate_python_syntax("y = [$" + ", ".join(str(i) for i in range(200)) + "]\n")
        assert error is not None
        assert error.endswith("...`")
        assert ": `y = [$0, 1" in error

    def test_no_text_when_the_error_is_past_the_last_line(self):
        error = SyntaxError("unexpected EOF", ("<string>", 99, 1, "x"))
        assert _describe_syntax_error(error, "a = 1") == "SyntaxError: unexpected EOF, line 99, column 1"

    def test_an_error_without_a_position_is_reported_by_its_message_alone(self):
        assert _describe_syntax_error(SyntaxError("bad"), "a = 1") == "SyntaxError: bad"

    def test_an_error_without_a_column_names_the_line_and_its_text(self):
        error = SyntaxError("bad", ("<string>", 1, None, "a = 1"))
        assert _describe_syntax_error(error, "a = 1") == "SyntaxError: bad, line 1: `a = 1`"

    def test_form_feed_does_not_shift_the_reported_line(self):
        error = validate_python_syntax("a = 1\x0c\nb = (\nc = 3\n")
        assert error is not None
        assert "line 2" in error
        assert error.endswith("`b = (`")

    def test_text_the_compiler_cannot_encode_is_refused_without_a_line(self):
        error = validate_python_syntax("name = '\ud800'")
        assert error == (
            "Python code cannot be parsed (UnicodeEncodeError): "
            "it is nested or chained too deeply, or holds text that cannot be encoded"
        )


class TestDetectPtcImports:
    """The skill or built-in tool a script imports, read from its syntax tree rather than matched in its text."""

    @pytest.mark.parametrize(
        "code",
        [
            "from skills.mail_skill import send",
            "import skills.mail_skill",
            "import skills.mail_skill as mail",
            "from mail_skill import send",
            "import mail_skill",
        ],
    )
    def test_every_static_form_of_a_skill_import_names_the_skill(self, code):
        assert detect_ptc_imports(code) == (True, "mail_skill")

    @pytest.mark.parametrize(
        "code", ["import tools", "import tools.fs", "from tools import fs", "from tools.fs import read"]
    )
    def test_every_static_form_of_a_built_in_tool_import_is_builtin(self, code):
        assert detect_ptc_imports(code) == (True, "__builtin__")

    def test_a_skill_import_outranks_a_built_in_tool_import_and_the_first_skill_wins(self):
        assert detect_ptc_imports("import tools.fs\nfrom b_skill import g\nfrom a_skill import f") == (True, "b_skill")

    @pytest.mark.parametrize(
        "code",
        [
            "import os\nfrom pathlib import Path",
            "import skills",
            "import skills.other",
            "from .mail_skill import send",
            "print('from skills.mail_skill import send')",
        ],
    )
    def test_imports_of_anything_else_are_not_ptc(self, code):
        assert detect_ptc_imports(code) == (False, None)

    @pytest.mark.parametrize(
        ("code", "expected"),
        [
            ('import importlib\nimportlib.import_module("skills.mail_skill")', (True, "mail_skill")),
            ('import importlib\nimportlib.import_module("mail_skill")', (True, "mail_skill")),
            ('__import__("skills.mail_skill")', (True, "mail_skill")),
            ('__import__("tools.fs")', (True, "__builtin__")),
        ],
    )
    def test_a_dynamic_import_with_a_literal_name_is_read_like_a_static_one(self, code, expected):
        assert detect_ptc_imports(code) == expected

    @pytest.mark.parametrize(
        "code",
        [
            'import importlib\nimportlib.import_module("os")',
            'import importlib\nimportlib.import_module("skills")',
            'import importlib\nimportlib.import_module("skills.other")',
            "import importlib\nimportlib.import_module(name)",
            "import importlib\nimportlib.import_module()",
            "__import__(1)",
            "print(1)\nlen([])",
        ],
    )
    def test_a_dynamic_import_that_names_no_skill_or_tool_is_not_ptc(self, code):
        assert detect_ptc_imports(code) == (False, None)

    def test_a_static_import_is_decided_before_any_dynamic_one(self):
        assert detect_ptc_imports('__import__("tools.fs")\nfrom a_skill import f') == (True, "a_skill")

    def test_source_that_does_not_parse_is_left_to_the_regex_fallback(self):
        assert detect_ptc_imports("from a_skill import (") is None
