"""A command that dies inside a private key, run through the real bash tool and a real shell.

A key whose end marker is missing is masked to the end of the text it sits in, so the exit code the tool puts behind
the output would go with it, and a command that failed would read as one that succeeded. The tool closes the key where
the program's output ends, so the exit code stays.
"""

from __future__ import annotations

import sys

import pytest

from myrm_agent_harness.agent.meta_tools.bash import read_exit_code
from tests.agent.meta_tools.bash.real_stack import RealBashStack
from tests.support.fake_secrets import key_body_lines

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell semantics")

_BEGIN = "-----BEGIN RSA PRIVATE KEY-----"
_END = "-----END RSA PRIVATE KEY-----"
_BODY = key_body_lines(3 * 64, 64, seed=11)


async def test_a_failing_command_that_stops_inside_a_key_still_reports_its_exit_code(
    shared_real_stack: RealBashStack,
) -> None:
    lines = " ".join(f"'{line}'" for line in _BODY)

    output = await shared_real_stack.run(f"printf '%s\\n' 'starting' '{_BEGIN}' {lines}; exit 3")

    assert f"starting\n{_BEGIN}\n...redacted...\n{_END}\n[exit_code: 3]" in output
    assert read_exit_code(output) == 3
    assert not any(line[:24] in output for line in _BODY)
