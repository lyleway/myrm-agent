"""Tests for the stored row shapes AgentRepository rehydrates into an AgentProfile."""

from app.database.models import Agent
from app.database.repositories.agent_repo import AgentRepository


class TestCommandBindingRows:
    def test_one_skill_form_becomes_a_single_skill_tuple(self) -> None:
        agent = Agent(id="a1", name="Agent1", command_bindings=[{"command_name": "cmd", "skill_id": "s1"}])

        profile = AgentRepository._agent_to_profile(agent)

        assert profile.command_bindings is not None
        binding = profile.command_bindings[0]
        assert (binding.command_name, binding.skill_ids) == ("cmd", ("s1",))
        assert (binding.description, binding.aliases, binding.instruction) == ("", (), "")

    def test_skill_ids_win_over_the_one_skill_form(self) -> None:
        row = {"command_name": "cmd", "skill_ids": ["s1", "s2"], "skill_id": "ignored"}
        agent = Agent(id="a1", name="Agent1", command_bindings=[row])

        profile = AgentRepository._agent_to_profile(agent)

        assert profile.command_bindings is not None
        assert profile.command_bindings[0].skill_ids == ("s1", "s2")

    def test_rows_without_a_command_name_or_skills_are_dropped(self) -> None:
        agent = Agent(
            id="a1",
            name="Agent1",
            command_bindings=[
                {"skill_ids": ["s1"]},
                {"command_name": "no-skills"},
                "not-a-row",
                {"command_name": "kept", "skill_ids": ["s1"]},
            ],
        )

        profile = AgentRepository._agent_to_profile(agent)

        assert profile.command_bindings is not None
        assert [binding.command_name for binding in profile.command_bindings] == ["kept"]


class TestStoredPreferences:
    def test_busy_input_mode_is_exposed_in_the_profile_metadata(self) -> None:
        stored = AgentRepository._agent_to_profile(Agent(id="a1", name="Agent1", busy_input_mode="steer"))
        unset = AgentRepository._agent_to_profile(Agent(id="a2", name="Agent2"))

        assert stored.metadata is not None
        assert stored.metadata["busy_input_mode"] == "steer"
        assert unset.metadata is not None
        assert unset.metadata["busy_input_mode"] is None


class TestEngineParams:
    def test_pareto_flags_and_cost_ratio_are_merged_into_engine_params(self) -> None:
        params = AgentRepository._prepare_engine_params(
            {"engine_params": {"max_tool_calls": 7}, "is_pareto_preset": True, "cost_reduction_ratio": "0.7"}
        )

        assert params == {"max_tool_calls": 7, "is_pareto_preset": True, "cost_reduction_ratio": 0.7}

    def test_nothing_set_projects_to_none(self) -> None:
        assert AgentRepository._prepare_engine_params({}) is None
        assert AgentRepository._prepare_engine_params({"engine_params": "not-a-dict"}) is None
