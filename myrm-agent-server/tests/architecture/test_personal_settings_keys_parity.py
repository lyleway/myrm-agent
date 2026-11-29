"""Every personal setting the settings screen persists is a field the server's value schema declares.

[POS]
tests/architecture/test_personal_settings_keys_parity.py

[INPUT]
- myrm-agent-frontend/src/services/config/configValues.ts: interface PersonalSettingsConfigValue
- app.schemas.personal_settings::PersonalSettingsConfigValue

[OUTPUT]
- Fails when the screen declares a ``personalSettings`` key the server would drop on save. A save stores the schema's dump, so
  such a key silently goes back to its default the next time the page loads.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.schemas.personal_settings import PersonalSettingsConfigValue

_VALUES_TS = Path(__file__).resolve().parents[3] / "myrm-agent-frontend" / "src" / "services" / "config" / "configValues.ts"
_SKIP_WITHOUT_FRONTEND = pytest.mark.skipif(not _VALUES_TS.is_file(), reason="frontend sources are not part of this checkout")

_INTERFACE_RE = re.compile(r"export interface PersonalSettingsConfigValue \{(?P<body>.*?)\n\}", re.DOTALL)
# The interface is flat: one property per line, indented two spaces.
_PROPERTY_RE = re.compile(r"^ {2}(?P<name>\w+)\??:", re.MULTILINE)


def _screen_keys() -> set[str]:
    match = _INTERFACE_RE.search(_VALUES_TS.read_text(encoding="utf-8"))
    assert match is not None, "PersonalSettingsConfigValue interface not found in configValues.ts"
    return set(_PROPERTY_RE.findall(match.group("body")))


@_SKIP_WITHOUT_FRONTEND
def test_the_screen_keys_are_read_from_the_interface() -> None:
    assert {"systemInstructions", "imageGeneration", "publicIngressBaseUrl"} <= _screen_keys()


@_SKIP_WITHOUT_FRONTEND
def test_the_server_declares_every_key_the_screen_persists() -> None:
    dropped = _screen_keys() - set(PersonalSettingsConfigValue.model_fields)

    assert not dropped, (
        f"configValues.ts declares personalSettings keys the server schema does not: {sorted(dropped)}; "
        "declare them on app.schemas.personal_settings.PersonalSettingsConfigValue or a save drops them"
    )
