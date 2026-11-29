"""Every way a source of saved sessions can fail is a refusal a client can tell apart from the others."""

from __future__ import annotations

import pytest
from myrm_agent_harness.api import SessionSourceError, SessionSourceErrorCode

from app.services.external_agents.session_import import SessionImportFailure
from app.services.external_agents.session_import.errors import from_source_error


@pytest.mark.parametrize("code", list(SessionSourceErrorCode))
def test_every_failure_of_a_source_has_a_refusal_that_keeps_what_the_source_said(code: SessionSourceErrorCode) -> None:
    refusal = from_source_error(SessionSourceError(code, "the source says why"))

    assert isinstance(refusal.reason, SessionImportFailure) and str(refusal) == "the source says why"


def test_no_two_failures_of_a_source_are_one_refusal() -> None:
    reasons = {from_source_error(SessionSourceError(code, "x")).reason for code in SessionSourceErrorCode}

    assert len(reasons) == len(SessionSourceErrorCode)
