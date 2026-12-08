"""Which backend class create_runtime makes of each backend_type, and the refusal of a type it does not know."""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.acp.runtime.factory import create_runtime
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig
from tests.toolkits.acp.host_paths import absolute

_WORKSPACE = absolute("tmp", "ws")


class TestCreateRuntime:
    """Tests for create_runtime factory function and backend_type dispatching."""

    def test_create_acp_runtime(self) -> None:
        cfg = RuntimeConfig(backend_type="acp", command="claude")
        rt = create_runtime("test", cfg, workspace=_WORKSPACE)
        assert rt.name == "test"
        assert rt.capabilities.supports_resume is True

    def test_create_cli_runtime(self) -> None:
        cfg = RuntimeConfig(backend_type="cli", command="claude")
        rt = create_runtime("test", cfg, workspace=_WORKSPACE)
        assert rt.name == "test"
        assert rt.capabilities.supports_resume is True

    def test_create_cli_runtime_no_resume(self) -> None:
        cfg = RuntimeConfig(backend_type="cli", command="gemini")
        rt = create_runtime("test", cfg, workspace=_WORKSPACE)
        assert rt.name == "test"
        assert rt.capabilities.supports_resume is False

    def test_unknown_backend_type_raises(self) -> None:
        cfg = RuntimeConfig(backend_type="acp", command="test")  # type: ignore[arg-type]
        object.__setattr__(cfg, "backend_type", "unknown_type")
        with pytest.raises(ValueError, match="Unknown backend_type"):
            create_runtime("test", cfg, workspace=_WORKSPACE)
