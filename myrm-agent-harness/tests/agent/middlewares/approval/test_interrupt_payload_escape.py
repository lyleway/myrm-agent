"""Every string the approval card shows leaves the harness with its invisible characters escaped.

A reason, a subject, a reviewer's note or a recovery hint is text the person reads, and a bidirectional control in it
(U+202E) reorders what they read. Dictionary keys and the payload's extensions are data and keep their own rules.
"""

from __future__ import annotations

import unicodedata

from langchain_core.messages import ToolCall

from myrm_agent_harness.agent.middlewares.approval._interrupt_payload import build_interrupt_payload
from myrm_agent_harness.agent.security.approval_reason import ApprovalReasonCode, CodedReason

_RLO = "\u202e"
_ESCAPED_RLO = "\\u{202E}"


def _hidden_characters(value: object) -> list[str]:
    """The format-category characters inside every string value of a nested payload."""
    if isinstance(value, str):
        return [char for char in value if unicodedata.category(char) == "Cf"]
    if isinstance(value, dict):
        return [char for item in value.values() for char in _hidden_characters(item)]
    if isinstance(value, list | tuple):
        return [char for item in value for char in _hidden_characters(item)]
    return []


def _first(payload: dict[str, object], name: str) -> dict[str, object]:
    entries = payload[name]
    assert isinstance(entries, list)
    entry = entries[0]
    assert isinstance(entry, dict)
    return entry


def _payload(
    reason: str, extra_ctx: dict[str, object], args: dict[str, object], workspace_root: str = "/ws"
) -> dict[str, object]:
    call = ToolCall(type="tool_call", name="file_write_tool", args=args, id="c1")
    payload, _ = build_interrupt_payload(
        [(0, call, "file_write", reason, extra_ctx)], "session-1", workspace_root=workspace_root
    )
    return payload


def test_the_text_the_person_reads_is_escaped_in_every_field() -> None:
    reason = CodedReason(f"Writing report{_RLO}fdp.exe", ApprovalReasonCode.SENSITIVE_FILE, f"report{_RLO}fdp.exe")
    extra_ctx: dict[str, object] = {
        "smart_denied": True,
        "reviewer_reason": f"looks like{_RLO}exfiltration",
        "recovery_hint": f"restore from{_RLO}backup",
        "batch_impact_summary": f"3 files{_RLO}",
    }

    payload = _payload(reason, extra_ctx, {"file_path": f"/ws/a{_RLO}b.txt"})

    request = _first(payload, "actionRequests")
    config = _first(payload, "reviewConfigs")
    assert request["description"] == f"Writing report{_ESCAPED_RLO}fdp.exe"
    assert request["reasonSubject"] == f"report{_ESCAPED_RLO}fdp.exe"
    assert request["reviewerReason"] == f"looks like{_ESCAPED_RLO}exfiltration"
    assert request["args"] == {"file_path": f"/ws/a{_ESCAPED_RLO}b.txt"}
    assert config["recoveryHint"] == f"restore from{_ESCAPED_RLO}backup"
    assert config["batchImpactSummary"] == f"3 files{_ESCAPED_RLO}"
    assert _hidden_characters([payload["actionRequests"], payload["reviewConfigs"]]) == []


def test_keys_and_the_extensions_stay_as_they_are() -> None:
    payload = _payload("needs approval", {}, {f"na{_RLO}me": "v"}, workspace_root=f"/ws{_RLO}x")

    args = _first(payload, "actionRequests")["args"]
    assert isinstance(args, dict)
    assert list(args) == [f"na{_RLO}me"]
    extensions = payload["extensions"]
    assert isinstance(extensions, dict)
    assert extensions["workspaceRoot"] == f"/ws{_RLO}x"
