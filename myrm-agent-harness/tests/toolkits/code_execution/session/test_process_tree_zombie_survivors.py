"""A descendant that has ended and only waits for its parent to collect it is no survivor to wait for.

Where nothing collects orphans (a container whose PID 1 does not reap), every descendant the stop killed stays a zombie
for good; waiting out the grace period for them would make each stop as slow as its worst case.
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Iterator

import psutil
import pytest

from myrm_agent_harness.toolkits.code_execution.session.process_tree import _reap_survivors, _running

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="a zombie is a POSIX process state")

_GRACE_S = 5.0


@pytest.fixture
def zombie() -> Iterator[psutil.Process]:
    """A child that has exited and that its parent (this test) has not collected yet."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        deadline = time.monotonic() + 10.0
        while psutil.Process(child.pid).status() != psutil.STATUS_ZOMBIE:
            assert time.monotonic() < deadline, "the child never ended"
            time.sleep(0.01)
        yield psutil.Process(child.pid)
    finally:
        child.wait()


def test_a_zombie_is_not_running(zombie: psutil.Process) -> None:
    assert not _running(zombie)


@pytest.mark.asyncio
async def test_reaping_does_not_wait_the_grace_period_out_for_a_zombie(zombie: psutil.Process) -> None:
    started = time.monotonic()

    await _reap_survivors([zombie], _GRACE_S)

    assert time.monotonic() - started < _GRACE_S / 2
