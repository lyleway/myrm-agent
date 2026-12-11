"""A host without the ACP SDK refuses the turn with the install guidance, and any other missing module is raised as it is.

The probe imports ``acp`` itself, so the two outcomes are told apart by the name of the module that could not be found.
"""

from __future__ import annotations

import importlib
import sys
from typing import NoReturn

import pytest

from myrm_agent_harness.toolkits.acp.runtime.acp.startup import StartRefusedError, require_acp_sdk
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode


def test_missing_sdk_is_refused_with_the_install_guidance(monkeypatch: pytest.MonkeyPatch) -> None:
    # A ``None`` entry in sys.modules makes importing ``acp`` fail as if the package were not installed.
    monkeypatch.setitem(sys.modules, "acp", None)

    with pytest.raises(StartRefusedError) as refusal:
        require_acp_sdk()

    assert refusal.value.reason == "acp_sdk_missing"
    assert refusal.value.error.code is AcpErrorCode.BACKEND_NOT_FOUND
    assert "pip install 'myrm-agent-harness[acp]'" in refusal.value.error.message


def test_another_missing_module_is_not_reported_as_a_missing_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing_import(name: str, package: str | None = None) -> NoReturn:
        raise ModuleNotFoundError("No module named 'pydantic_core'", name="pydantic_core")

    monkeypatch.setattr(importlib, "import_module", failing_import)

    with pytest.raises(ModuleNotFoundError, match="pydantic_core"):
        require_acp_sdk()
