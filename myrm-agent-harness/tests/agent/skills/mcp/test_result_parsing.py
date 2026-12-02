"""The Python value a PTC script receives for what an MCP tool returned.

[INPUT]
- myrm_agent_harness.agent.skills.mcp.result_parsing::parse_mcp_result (POS: raw MCP result to the data a script works with)
- myrm_agent_harness.core.security.detection.content_boundary::wrap_untrusted (POS: the security envelope the host wraps around untrusted text)

[OUTPUT]
- Tests of the result shapes the parser reads.

[POS]
The envelope, the tuple and the JSON-in-text shapes of an MCP result all reach a script as the plain data inside.
"""

from __future__ import annotations

from myrm_agent_harness.agent.skills.mcp.result_parsing import _extract_text_content, parse_mcp_result
from myrm_agent_harness.core.security.detection.content_boundary import wrap_untrusted


def test_parse_text_dict_extracts_json() -> None:
    assert parse_mcp_result({"type": "text", "text": '{"ok": true}'}) == {"ok": True}


def test_parse_tuple_content() -> None:
    assert parse_mcp_result(([{"type": "text", "text": "hello"}], None)) == "hello"


def test_parse_string_list() -> None:
    assert parse_mcp_result(['{"a": 1}']) == {"a": 1}


def test_parse_plain_string() -> None:
    assert parse_mcp_result("plain") == "plain"


def test_parse_untrusted_envelope_string_for_ptc() -> None:
    assert parse_mcp_result(wrap_untrusted("2026-08-05", source="mcp:get_current_date")) == "2026-08-05"


def test_parse_untrusted_envelope_json_for_ptc() -> None:
    wrapped = wrap_untrusted('[{"station_code":"VNP"}]', source="mcp:stations")
    assert parse_mcp_result(wrapped) == [{"station_code": "VNP"}]


def test_extract_non_dict_passthrough() -> None:
    assert _extract_text_content(42) == 42
