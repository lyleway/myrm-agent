"""The key names the vocabulary hands a platform's input layer, for the tests that hold them against its real table."""

from __future__ import annotations

from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.computer_use.keys.vocabulary import KEY_EXITS

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.platform import OSType


def backend_names(platform: OSType) -> frozenset[str]:
    """Every name the platform's input layer is handed: what its real key table must contain."""
    return frozenset(name for exits in KEY_EXITS.values() if (name := exits.on(platform)) is not None)
