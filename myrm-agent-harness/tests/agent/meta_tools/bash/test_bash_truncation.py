from myrm_agent_harness.agent.meta_tools.bash import read_exit_code
from myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool import _format_result, _truncate_bash_output
from myrm_agent_harness.core.security.redact import redact_sensitive_text
from tests.agent.meta_tools.bash.secret_shapes import key_block, key_body


def test_truncate_bash_output_no_truncation() -> None:
    output = "short text"
    truncated, was_truncated, meta = _truncate_bash_output(output, max_chars=100)
    assert truncated == "short text"
    assert was_truncated is False
    assert meta == {}


def test_truncate_bash_output_with_truncation() -> None:
    output = "a" * 200
    truncated, was_truncated, meta = _truncate_bash_output(output, max_chars=100)
    assert was_truncated is True
    assert "SYSTEM WARNING" in truncated
    assert "skipped" in truncated
    assert meta["type"] == "bash"
    assert meta["total_lines"] == 1
    assert meta["shown_chars"] == 100
    assert "total_mb" in meta

    assert "file_read_tool" in truncated
    assert "grep" not in truncated


def test_truncate_bash_output_preserves_head_and_tail() -> None:
    """Middle truncation must preserve first and last portions."""
    output = "HEAD_MARKER" + "x" * 200 + "TAIL_MARKER"
    truncated, was_truncated, _ = _truncate_bash_output(output, max_chars=100)
    assert was_truncated is True
    assert "HEAD_MARKER" in truncated
    assert "TAIL_MARKER" in truncated


def test_truncate_bash_output_at_exact_boundary() -> None:
    """Output exactly at max_chars should not be truncated."""
    output = "a" * 100
    truncated, was_truncated, meta = _truncate_bash_output(output, max_chars=100)
    assert was_truncated is False
    assert truncated == output
    assert meta == {}


def test_format_result_with_truncation() -> None:
    result_dict = {"stdout": "a" * 10000, "exit_code": "0"}
    formatted, was_truncated, meta = _format_result(result_dict, "echo a")
    assert was_truncated is True
    assert meta["type"] == "bash"
    assert "SYSTEM WARNING" in formatted


def _output_with_a_key_cut_through_the_head() -> tuple[str, list[str]]:
    """10,000 characters whose key starts 50 characters before the 4,000 that the cut keeps of the head."""
    body = key_body(30)
    return "line\n" * 790 + "\n".join(key_block(body=body)) + "\n" + "tail\n" * 800, body


def test_truncate_bash_output_closes_a_key_the_cut_leaves_open_in_the_head() -> None:
    output, body = _output_with_a_key_cut_through_the_head()

    truncated, was_truncated, _ = _truncate_bash_output(output)

    head, warning, tail = truncated.partition("\n\n...[ SYSTEM WARNING")
    assert was_truncated is True
    assert head.endswith("-----BEGIN RSA PRIVATE KEY-----\n...redacted...\n-----END RSA PRIVATE KEY-----")
    assert warning
    assert tail.endswith("tail\n" * 10)
    assert not any(line in truncated for line in body)
    assert redact_sensitive_text(truncated) == truncated


def test_format_result_keeps_the_warning_the_tail_and_the_exit_code_of_an_output_cut_through_a_key() -> None:
    output, body = _output_with_a_key_cut_through_the_head()

    formatted, was_truncated, _ = _format_result({"stdout": output, "exit_code": "1"})

    assert was_truncated is True
    assert "SYSTEM WARNING" in formatted
    assert "tail\n" * 10 in formatted
    assert read_exit_code(formatted) == 1
    assert not any(line in formatted for line in body)
