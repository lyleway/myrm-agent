"""Code handed to an interpreter on the command line is refused, however the flag and the code are spelled.

The code may follow its flag without a space (``perl -e'...'``), and node runs its code with ``-p`` as with ``-e``. A
socket module preloaded for inline code is refused as a reverse shell's connection. A script file run by the same
runtime is not inline code and stays allowed, and so does an in-place edit (``perl -pi -e``), which the path guard reads.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.code_execution.security.validator import validate_command


@pytest.mark.parametrize(
    "command",
    [
        "bun -e 'console.log(1)'",
        "bun --eval 'console.log(1)'",
        "bun -e'console.log(1)'",
        "deno eval 'console.log(1)'",
        "osascript -e 'do shell script \"id\"'",
        "osascript -l JavaScript -e 'Application(\"Finder\")'",
        "osascript -l JavaScript -e'Application(\"Finder\")'",
        "pwsh -Command 'Get-ChildItem'",
        "pwsh -Command'Get-ChildItem'",
        "pwsh -NoProfile -c 'Get-Date'",
        "powershell -COMMAND Get-Date",
        "powershell -EncodedCommand ZQBjAGgAbwA=",
        "pwsh -enc ZQBjAGgAbwA=",
        "node -e 'console.log(1)'",
        "node -e'console.log(1)'",
        "node --eval='console.log(1)'",
        "node -p 'process.version'",
        "node --print 'process.version'",
        "perl -e 'print 1'",
        "perl -e'print 1'",
        "perl -E 'say 1'",
        "perl -MSocket -e 'print 1'",
        "perl -MIO::Socket::INET -e 'print 1'",
        "perl -MIO -e 'print 1'",
        "ruby -e 'puts 1'",
        "ruby -e'puts 1'",
        "ruby -rsocket -e 'puts 1'",
        "ruby -r socket -e 'puts 1'",
        "php -r 'echo 1;'",
        "php -r'echo 1;'",
        "lua -e 'print(1)'",
        "lua -e'print(1)'",
    ],
)
def test_inline_code_for_these_interpreters_is_refused(command: str) -> None:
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
        "perl -MSocket script.pl",
        "perl -MIO::Handle script.pl",
        "perl -pi -e 's/a/b/' notes.txt",
        "ruby -rsocket script.rb",
        "lua -E script.lua",
        "php script.php",
    ],
)
def test_a_script_file_run_by_these_runtimes_is_allowed(command: str) -> None:
    assert validate_command(command).is_safe
