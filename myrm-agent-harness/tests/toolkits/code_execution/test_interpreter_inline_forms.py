"""Code handed to bun, deno, osascript and PowerShell on the command line is refused, as ``node -e`` already is.

A script file run by the same runtime is not inline code and stays allowed.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.code_execution.security.validator import validate_command


@pytest.mark.parametrize(
    "command",
    [
        "bun -e 'console.log(1)'",
        "bun --eval 'console.log(1)'",
        "deno eval 'console.log(1)'",
        "osascript -e 'do shell script \"id\"'",
        "osascript -l JavaScript -e 'Application(\"Finder\")'",
        "pwsh -Command 'Get-ChildItem'",
        "pwsh -NoProfile -c 'Get-Date'",
        "powershell -COMMAND Get-Date",
        "powershell -EncodedCommand ZQBjAGgAbwA=",
        "pwsh -enc ZQBjAGgAbwA=",
    ],
)
def test_inline_code_for_these_runtimes_is_refused(command: str) -> None:
    result = validate_command(command)

    assert not result.is_safe
    assert result.reason is not None
    assert "inline execution" in result.reason


@pytest.mark.parametrize(
    "command",
    [
        "bun run build",
        "deno run main.ts",
        "osascript script.scpt",
        "pwsh ./build.ps1",
        "pwsh -ExecutionPolicy Bypass -File build.ps1",
    ],
)
def test_a_script_file_run_by_these_runtimes_is_allowed(command: str) -> None:
    assert validate_command(command).is_safe
