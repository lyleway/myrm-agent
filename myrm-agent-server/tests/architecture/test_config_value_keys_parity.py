"""Every key the frontend declares for a config value is a field the server's value schema declares.

[POS]
tests/architecture/test_config_value_keys_parity.py

[INPUT]
- myrm-agent-frontend/src/services/config/configValues.ts, configPolicyValues.ts: interface ConfigValueMap and the value
  interfaces it names
- app.schemas.config::OMNI_CONFIG_MODELS

[OUTPUT]
- Fails when the frontend declares a top-level key of a config value that has a server schema, and the schema would drop it on
  save. A save stores the schema's dump, so such a key silently goes back to its default the next time the page loads.
"""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path

import pytest
from pydantic import BaseModel

from app.schemas.config import OMNI_CONFIG_MODELS

_CONFIG_DIR = Path(__file__).resolve().parents[3] / "myrm-agent-frontend" / "src" / "services" / "config"
_VALUE_FILES = ("configValues.ts", "configPolicyValues.ts")
_SKIP_WITHOUT_FRONTEND = pytest.mark.skipif(
    not all((_CONFIG_DIR / name).is_file() for name in _VALUE_FILES),
    reason="frontend sources are not part of this checkout",
)

# The interfaces are flat: one property per line, indented two spaces.
_PROPERTY_RE = re.compile(r"^ {2}(?P<name>\w+)\??:", re.MULTILINE)
_VALUE_TYPE_RE = re.compile(r"^ {2}(?P<key>\w+): (?P<type>\w+);", re.MULTILINE)


@cache
def _frontend_source() -> str:
    return "\n".join((_CONFIG_DIR / name).read_text(encoding="utf-8") for name in _VALUE_FILES)


def _interface_body(name: str) -> str:
    match = re.search(rf"export interface {name} \{{(?P<body>.*?)\n\}}", _frontend_source(), re.DOTALL)
    assert match is not None, f"interface {name} not found in {_VALUE_FILES}"
    return match.group("body")


def _frontend_keys(config_key: str) -> set[str]:
    value_type = dict(_VALUE_TYPE_RE.findall(_interface_body("ConfigValueMap"))).get(config_key)
    assert value_type is not None, f"ConfigValueMap does not pair {config_key} with an interface"
    return set(_PROPERTY_RE.findall(_interface_body(value_type)))


def _stored_names(model: type[BaseModel]) -> set[str]:
    """The names a save stores the model's fields under: the dump is by alias."""
    return {info.serialization_alias or info.alias or name for name, info in model.model_fields.items()}


@_SKIP_WITHOUT_FRONTEND
def test_the_keys_are_read_from_the_interfaces() -> None:
    assert {"systemInstructions", "imageGeneration", "publicIngressBaseUrl"} <= _frontend_keys("personalSettings")


@_SKIP_WITHOUT_FRONTEND
@pytest.mark.parametrize("config_key", sorted(OMNI_CONFIG_MODELS))
def test_the_server_declares_every_key_the_frontend_persists(config_key: str) -> None:
    frontend_keys = _frontend_keys(config_key)
    assert frontend_keys, f"no keys were read for {config_key}"

    dropped = frontend_keys - _stored_names(OMNI_CONFIG_MODELS[config_key])

    assert not dropped, (
        f"the frontend declares {config_key} keys the server schema does not: {sorted(dropped)}; "
        "declare them on the schema registered in app.schemas.config.OMNI_CONFIG_MODELS or a save drops them"
    )
