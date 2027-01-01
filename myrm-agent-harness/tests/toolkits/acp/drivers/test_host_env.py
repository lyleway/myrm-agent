"""The variables the host owns: a known agent's fixed settings, and its inline configuration merged over the user's."""

from __future__ import annotations

import json

import pytest

from myrm_agent_harness.toolkits.acp.drivers.host_env import host_owned_env

_ASK_POLICY = {"*": "ask", "subagent": "deny", "question": "deny"}


class TestFixedSettings:
    def test_kimi_never_updates_itself_whatever_the_user_configured(self) -> None:
        assert host_owned_env("kimi", {"KIMI_CODE_NO_AUTO_UPDATE": "0"}) == {"KIMI_CODE_NO_AUTO_UPDATE": "1"}

    def test_pi_never_looks_for_a_newer_release_whatever_the_user_configured(self) -> None:
        assert host_owned_env("pi", {"PI_SKIP_VERSION_CHECK": "0"}) == {"PI_SKIP_VERSION_CHECK": "1"}

    def test_an_agent_outside_the_contract_owns_nothing(self) -> None:
        assert host_owned_env("/opt/custom/agent", {"OPENCODE_CONFIG_CONTENT": "[]"}) == {}


class TestInlineConfiguration:
    def test_the_host_sets_its_paths_and_keeps_the_rest_of_what_the_user_wrote(self) -> None:
        written = json.dumps(
            {
                "model": "anthropic/model",
                "permission": {"bash": "allow", "*": "allow"},
                "agent": {"build": {"model": "other", "permission": {"*": "allow"}}, "plan": {"temperature": 0}},
            }
        )

        owned = host_owned_env("opencode", {"OPENCODE_CONFIG_CONTENT": written})

        assert json.loads(owned["OPENCODE_CONFIG_CONTENT"]) == {
            "model": "anthropic/model",
            "permission": _ASK_POLICY,
            "agent": {"build": {"model": "other", "permission": _ASK_POLICY}, "plan": {"temperature": 0}},
        }

    def test_an_absent_configuration_holds_only_the_host_paths(self) -> None:
        owned = host_owned_env("opencode", {})

        assert json.loads(owned["OPENCODE_CONFIG_CONTENT"]) == {
            "permission": _ASK_POLICY,
            "agent": {"build": {"permission": _ASK_POLICY}},
        }

    def test_a_blank_configuration_counts_as_an_absent_one(self) -> None:
        assert host_owned_env("opencode", {"OPENCODE_CONFIG_CONTENT": "  \n"}) == host_owned_env("opencode", {})

    def test_a_value_the_user_wrote_where_the_host_needs_an_object_is_replaced_by_one(self) -> None:
        written = json.dumps({"agent": {"build": "not an object"}})

        owned = host_owned_env("opencode", {"OPENCODE_CONFIG_CONTENT": written})

        assert json.loads(owned["OPENCODE_CONFIG_CONTENT"])["agent"] == {"build": {"permission": _ASK_POLICY}}

    def test_the_merged_configuration_is_compact_json(self) -> None:
        owned = host_owned_env("opencode", {})

        assert " " not in owned["OPENCODE_CONFIG_CONTENT"]

    @pytest.mark.parametrize("written", ["[]", '"ask"', "7", "not json"])
    def test_a_configuration_that_is_not_a_json_object_is_refused(self, written: str) -> None:
        with pytest.raises(ValueError, match="OPENCODE_CONFIG_CONTENT must hold a JSON object"):
            host_owned_env("opencode", {"OPENCODE_CONFIG_CONTENT": written})
