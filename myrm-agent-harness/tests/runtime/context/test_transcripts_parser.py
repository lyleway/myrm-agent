"""Unit tests for the transcript path remapper and tool compactor."""

from __future__ import annotations

from myrm_agent_harness.runtime.context.transcripts import SandboxPathRemapper, ToolOutputCompactor


def test_sandbox_path_remapper() -> None:
    host_root = "/Users/alice/projects/my-app"
    remapper = SandboxPathRemapper(host_root=host_root, sandbox_root="/workspace")

    original_text = "I modified /Users/alice/projects/my-app/src/main.py successfully."
    remapped_text = remapper.remap_text(original_text)
    assert remapped_text == "I modified /workspace/src/main.py successfully."

    args = {
        "file_path": "/Users/alice/projects/my-app/README.md",
        "commands": ["cat /Users/alice/projects/my-app/package.json"],
        "count": 5,
    }
    remapped_args = remapper.remap_arguments(args)
    assert remapped_args["file_path"] == "/workspace/README.md"
    assert remapped_args["commands"] == ["cat /workspace/package.json"]
    assert remapped_args["count"] == 5


def test_tool_output_compactor() -> None:
    from myrm_agent_harness.runtime.context.transcripts.types import CanonicalToolCall

    compactor = ToolOutputCompactor(threshold_bytes=100, head_lines=2, tail_lines=2)

    # Short output: not compacted
    short_call = CanonicalToolCall(
        call_id="call-1",
        tool_name="view_file",
        arguments={"path": "a.txt"},
        output="Line 1\nLine 2\nLine 3",
    )
    res_short = compactor.compact(short_call)
    assert not res_short.compacted
    assert res_short.output == "Line 1\nLine 2\nLine 3"

    # Giant output: compacted
    giant_lines = [f"Log line {i} with lots of characters to exceed threshold quickly" for i in range(50)]
    giant_text = "\n".join(giant_lines)
    giant_call = CanonicalToolCall(
        call_id="call-2",
        tool_name="run_shell",
        arguments={"cmd": "build"},
        output=giant_text,
    )
    res_giant = compactor.compact(giant_call)
    assert res_giant.compacted
    assert res_giant.original_size_bytes > 100
    assert "omitted" in (res_giant.output or "")
    assert res_giant.output.startswith(f"{giant_lines[0]}\n{giant_lines[1]}")


def test_path_remapper_edge_cases() -> None:
    from myrm_agent_harness.runtime.context.transcripts.path_remapper import remap_path_string

    # 1. No host_root configured (passthrough)
    noop_remapper = SandboxPathRemapper(host_root=None, sandbox_root="/workspace")
    assert noop_remapper.remap_text("sample /Users/dev/file.txt") == "sample /Users/dev/file.txt"
    assert noop_remapper.remap_text("") == ""
    assert noop_remapper.remap_arguments({"path": "/Users/dev/file.txt"}) == {"path": "/Users/dev/file.txt"}

    # 2. Nested dict, non-string list items, and pure functional utility
    active_remapper = SandboxPathRemapper(host_root="/host/dir", sandbox_root="/container/dir")
    complex_args: dict[str, object] = {
        "nested": {"deep_path": "/host/dir/config.json"},
        "mixed_list": ["/host/dir/1.py", 100, None, True],
        "number": 42,
    }
    remapped = active_remapper.remap_arguments(complex_args)
    nested_res = remapped["nested"]
    assert isinstance(nested_res, dict)
    assert nested_res["deep_path"] == "/container/dir/config.json"
    assert remapped["mixed_list"] == ["/container/dir/1.py", 100, None, True]
    assert remapped["number"] == 42

    functional_res = remap_path_string("/host/dir/app.py", host_prefix="/host/dir", sandbox_target="/sandbox")
    assert functional_res == "/sandbox/app.py"


def test_tool_compactor_edge_cases() -> None:
    from myrm_agent_harness.runtime.context.transcripts.tool_compactor import compact_tool_output
    from myrm_agent_harness.runtime.context.transcripts.types import CanonicalToolCall

    # None output passthrough
    call_none = CanonicalToolCall(call_id="c0", tool_name="bash", arguments={}, output=None)
    assert compact_tool_output(call_none).output is None

    # Single-line massive text exceeding threshold but with few lines
    huge_single_line = "A" * 3000
    call_huge_line = CanonicalToolCall(call_id="c1", tool_name="cat", arguments={}, output=huge_single_line)
    res_huge = ToolOutputCompactor(threshold_bytes=1000).compact(call_huge_line)
    assert res_huge.compacted
    assert "truncated" in (res_huge.output or "")
