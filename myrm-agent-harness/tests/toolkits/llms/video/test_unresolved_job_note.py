"""What a failed run tells its reader about the upstream job it left behind.

[POS]
Unit tests of ``unresolved_job_note`` and ``JobTrace.unresolved_job_id`` over every state a run can end in.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import SubmitOutcome
from myrm_agent_harness.toolkits.llms.video.job_runner import unresolved_job_note
from myrm_agent_harness.toolkits.llms.video.models import (
    JobState,
    JobTrace,
    ProviderJob,
)

# --- what a failure tells the reader about the job -------------------------------------------------------------------


_NOTE_CASES: list[tuple[str, JobTrace, Callable[[str], bool]]] = [
    ("failed upstream says nothing", JobTrace(ProviderJob("j"), JobState.FAILED), lambda note: note == ""),
    (
        "running job is named and may still bill",
        JobTrace(ProviderJob("j-7"), JobState.RUNNING),
        lambda note: "j-7" in note and "still finish and be billed" in note and "do not resubmit" in note,
    ),
    (
        "unread job is treated as running",
        JobTrace(ProviderJob("j-8")),
        lambda note: "j-8" in note and "still finish and be billed" in note,
    ),
    (
        "succeeded job without a video may have been billed",
        JobTrace(ProviderJob("j-9"), JobState.SUCCEEDED),
        lambda note: "j-9" in note and "may have been billed" in note,
    ),
    (
        "job without an id is still described",
        JobTrace(ProviderJob(""), JobState.SUCCEEDED),
        lambda note: "The provider's job" in note and "may have been billed" in note,
    ),
    (
        "uncertain submission without a job",
        JobTrace(submit_outcome=SubmitOutcome.UNCERTAIN),
        lambda note: "may have accepted the request" in note and "do not resubmit" in note,
    ),
    ("refused submission says nothing", JobTrace(submit_outcome=SubmitOutcome.REJECTED), lambda note: note == ""),
    (
        "unaccepted submission says nothing",
        JobTrace(submit_outcome=SubmitOutcome.NOT_ACCEPTED),
        lambda note: note == "",
    ),
    ("no submission at all says nothing", JobTrace(), lambda note: note == ""),
]


@pytest.mark.parametrize(("name", "trace", "holds"), _NOTE_CASES, ids=[case[0] for case in _NOTE_CASES])
def test_the_note_tells_what_the_job_left_behind(name: str, trace: JobTrace, holds: Callable[[str], bool]) -> None:
    assert holds(unresolved_job_note(trace)), (name, unresolved_job_note(trace))


def test_a_failed_job_is_not_reported_as_unresolved() -> None:
    assert JobTrace(ProviderJob("j"), JobState.FAILED).unresolved_job_id is None
    assert JobTrace(ProviderJob("j"), JobState.RUNNING).unresolved_job_id == "j"
    assert JobTrace(ProviderJob("j"), JobState.SUCCEEDED).unresolved_job_id == "j"
    assert JobTrace(ProviderJob("")).job_id is None
