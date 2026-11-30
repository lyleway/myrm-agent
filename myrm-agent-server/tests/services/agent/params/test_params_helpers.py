"""What the request readers of the parameter layer hand to the converter.

[INPUT]
- app.services.agent.params.helpers (POS: privacy field, network preference and query text readers)
- app.services.agent.params.models::AgentRequest (POS: request DTO the privacy fields are read from)

[OUTPUT]
- Pins which privacy fields a request carries forward, when the code-execution network preference counts as set, and
  how plain text is taken from a multimodal query

[POS]
The converter merges what a request says with the persisted settings. A field the client left out must stay out of
what these readers return: returned as an empty value it would override the persisted setting instead of following it.
"""

from __future__ import annotations

import pytest

from app.services.agent.params.helpers import (
    _extract_code_execution_network,
    _extract_text_from_query,
    _requested_privacy_params,
)
from app.services.agent.params.models import AgentRequest, MultimodalQuery

_ACTIONS_AND_LISTS: dict[str, object] = {
    "privacy_s2_action": "warn",
    "privacy_s3_action": "block",
    "privacy_custom_keywords_s2": ["falcon"],
    "privacy_custom_keywords_s3": ["osprey"],
    "privacy_custom_patterns_s2": [r"EMP-\d{6}"],
    "privacy_custom_patterns_s3": [r"ACC-\d{8}"],
    "privacy_sensitive_tools_s2": ["shell"],
    "privacy_sensitive_tools_s3": ["email"],
}
_IMAGE: dict[str, object] = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}


def _request(**fields: object) -> AgentRequest:
    return AgentRequest.model_validate({"message_id": "msg-request-readers", **fields})


def test_a_request_with_protection_on_carries_every_field_it_sent() -> None:
    params = _requested_privacy_params(_request(privacy_enabled=True, privacy_deep_scan=True, **_ACTIONS_AND_LISTS))

    assert params == {"privacy_enabled": True, "privacy_deep_scan": True, **_ACTIONS_AND_LISTS}


def test_a_field_the_client_left_out_stays_out_so_the_persisted_setting_fills_it() -> None:
    assert _requested_privacy_params(_request(privacy_enabled=True)) == {"privacy_enabled": True}
    assert _requested_privacy_params(_request(privacy_enabled=True, privacy_s3_action="block")) == {
        "privacy_enabled": True,
        "privacy_s3_action": "block",
    }


def test_an_explicit_off_is_the_clients_choice_and_silence_is_not() -> None:
    assert _requested_privacy_params(_request(privacy_enabled=False)) == {"privacy_enabled": False}
    assert _requested_privacy_params(_request()) == {}


def test_protection_off_carries_no_policy_but_an_explicit_deep_scan_choice_still_counts() -> None:
    assert _requested_privacy_params(_request(privacy_enabled=False, **_ACTIONS_AND_LISTS)) == {"privacy_enabled": False}
    assert _requested_privacy_params(_request(privacy_deep_scan=False)) == {"privacy_deep_scan": False}


@pytest.mark.parametrize(
    ("personal_settings", "expected"),
    [
        (None, None),
        ({}, None),
        ({"theme": "dark"}, None),
        ({"codeExecutionAllowNetwork": True}, True),
        ({"codeExecutionAllowNetwork": False}, False),
        ({"codeExecutionAllowNetwork": "yes"}, None),
        ({"codeExecutionAllowNetwork": 1}, None),
    ],
)
def test_the_network_preference_counts_as_set_only_when_it_is_a_real_boolean(
    personal_settings: dict[str, object] | None, expected: bool | None
) -> None:
    assert _extract_code_execution_network(personal_settings) is expected


def test_the_text_of_a_plain_query_is_the_query() -> None:
    assert _extract_text_from_query("look at this") == "look at this"


def test_the_text_of_a_multimodal_query_is_its_text_parts_joined_by_a_space() -> None:
    query: MultimodalQuery = [
        {"type": "text", "text": "look at"},
        _IMAGE,
        {"type": "text", "text": 42},
        {"type": "text", "text": "this"},
    ]

    assert _extract_text_from_query(query) == "look at this"


def test_a_query_without_text_parts_has_no_text() -> None:
    assert _extract_text_from_query([_IMAGE]) == ""
