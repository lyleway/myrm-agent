"""The two model tiers of ``.env.test`` the security reviewer is tried on, each built the way the product builds a chat model.

[INPUT]
- tests.api.agent.utils::get_base_model_config, get_lite_model_selection (POS: the BASIC and LITE models of ``.env.test``)
- myrm_agent_harness.toolkits.llms::TransportChatModel (POS: the chat model every agent call goes through)

[OUTPUT]
- TIER_PARAMS: pytest parameters for a test that runs once per tier whose API key the environment holds (the others skip)
- reviewer_model(tier): that tier's model at temperature 0, which is how the server builds the reviewer's model

[POS]
A reviewer runs on the user's default model (the BASIC tier here) or on a lightweight model chosen for it in the Smart Guard
settings (the LITE tier here); a verdict that holds on one tier says nothing about the other, so the real-model reviewer tests
take both from here instead of each building a model of its own.
"""

from __future__ import annotations

import os
from typing import Literal

import pytest
from myrm_agent_harness.toolkits.llms import TransportChatModel

from tests.api.agent.utils import get_base_model_config, get_lite_model_selection

Tier = Literal["BASIC", "LITE"]
_API_KEY_ENV: dict[Tier, str] = {"BASIC": "BASIC_API_KEY", "LITE": "LITE_API_KEY"}
TIER_PARAMS = [
    pytest.param(tier, id=tier, marks=pytest.mark.skipif(not os.environ.get(key), reason=f"Live E2E requires {key}"))
    for tier, key in _API_KEY_ENV.items()
]

# A reasoning model spends its output budget on hidden reasoning before the answer starts; a smaller cap leaves the answer empty.
_OUTPUT_TOKEN_BUDGET = 16384


def reviewer_model(tier: Tier) -> TransportChatModel:
    if tier == "LITE":
        selection = get_lite_model_selection()
        return TransportChatModel(
            model=str(selection["model"]),
            api_key=os.environ["LITE_API_KEY"],
            api_base=str(selection["baseUrl"]).strip() or None,
            temperature=0,
            max_tokens=_OUTPUT_TOKEN_BUDGET,
        )
    config = get_base_model_config()
    return TransportChatModel(
        model=str(config["model"]),
        api_key=str(config.get("api_key") or ""),
        api_base=str(config.get("base_url") or "").strip() or None,
        temperature=0,
        max_tokens=_OUTPUT_TOKEN_BUDGET,
    )
