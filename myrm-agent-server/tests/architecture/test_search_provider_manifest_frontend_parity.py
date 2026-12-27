"""Search provider list: the keys the server sends are exactly the fields the Settings client declares.

[POS]
tests/architecture/test_search_provider_manifest_frontend_parity.py

[INPUT]
- app.core.integrations.search_catalog.models: `SearchProviderManifestEntry`, serialised by the route with its aliases
- myrm-agent-frontend services/mcp-integration-api.ts: the `SearchProviderManifestEntry` interface the client reads (re-exported by `services/llm-config.ts`)

[OUTPUT]
- Fails when the server sends a key the client does not declare, or the client declares one the server does not send.
  Neither side fails on its own: a key the client never declares is dead weight, and one the server never sends reads
  as `undefined`: the search dialog then treats every provider as not ready and disables its verify and save buttons.
"""

from __future__ import annotations

import re

import pytest

from app.core.integrations.search_catalog.models import SearchProviderManifestEntry
from tests.support.frontend_api_paths import FRONTEND_SRC

_CLIENT = FRONTEND_SRC / "services" / "mcp-integration-api.ts"

_INTERFACE_RE = re.compile(r"export interface SearchProviderManifestEntry\s*\{(?P<body>.*?)\n\}", re.DOTALL)
# Two-space indentation: a field of the interface itself, not of a nested object type.
_FIELD_RE = re.compile(r"^ {2}(?P<name>[A-Za-z_]\w*)\??\s*:", re.MULTILINE)


def declared_client_fields(source: str) -> set[str]:
    """Field names of the client's `SearchProviderManifestEntry` interface."""
    match = _INTERFACE_RE.search(source)
    assert match, "interface SearchProviderManifestEntry not found in the Settings client"
    fields = set(_FIELD_RE.findall(match.group("body")))
    assert fields, "interface SearchProviderManifestEntry declares no fields"
    return fields


def sent_by_the_route() -> set[str]:
    """Keys of one entry as the route serialises it (`model_dump(by_alias=True, mode="json")`)."""
    return set(SearchProviderManifestEntry(slug="probe", name="Probe").model_dump(by_alias=True, mode="json"))


@pytest.mark.skipif(not _CLIENT.is_file(), reason="frontend sources are not part of this checkout")
def test_the_client_declares_exactly_the_keys_the_route_sends() -> None:
    declared = declared_client_fields(_CLIENT.read_text(encoding="utf-8"))
    sent = sent_by_the_route()

    assert declared == sent, {"never_sent": sorted(declared - sent), "never_declared": sorted(sent - declared)}


def test_the_reader_notices_a_field_the_client_stops_declaring() -> None:
    """Calibration: the reader sees a declared field, optional ones too, and misses it once its line is gone."""
    source = (
        "export interface SearchProviderManifestEntry {\n"
        "  slug: string;\n"
        "  /** Says what the field is for. */\n"
        "  acceptsNewConfig: boolean;\n"
        "  optionalField?: string;\n"
        "}\n"
    )

    assert declared_client_fields(source) == {"slug", "acceptsNewConfig", "optionalField"}
    assert declared_client_fields(source.replace("  acceptsNewConfig: boolean;\n", "")) == {"slug", "optionalField"}
