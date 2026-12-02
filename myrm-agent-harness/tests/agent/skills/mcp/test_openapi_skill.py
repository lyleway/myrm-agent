"""The script skill of an OpenAPI service: how it is named, described and documented, and what answers its calls."""

from __future__ import annotations

import logging
from collections.abc import Mapping

import pytest

from myrm_agent_harness.agent.skills.mcp.core_generator import mcp_skill_generator
from myrm_agent_harness.agent.skills.mcp.openapi_skill import build_openapi_skills
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
from myrm_agent_harness.toolkits.openapi_bridge import (
    OpenAPIService,
    OpenAPIServiceConfig,
    ParsedEndpoint,
    ParsedSpec,
)

_LIST = ParsedEndpoint(
    operation_id="listPets",
    method="GET",
    path="/pets",
    summary="List pets",
    param_schema={"type": "object", "properties": {"limit": {"type": "integer"}}},
    query_param_keys={"limit"},
    response_schema={
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"id": {"type": "integer"}, "name": {"type": "string"}},
            "required": ["id"],
        },
    },
)
_GET = ParsedEndpoint(
    operation_id="getPet",
    method="GET",
    path="/pets/{id}",
    summary="Get a pet",
    param_schema={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    path_param_keys={"id"},
)


class _RecordingService(OpenAPIService):
    """A service whose calls are recorded instead of sent."""

    def __init__(self, config: OpenAPIServiceConfig, spec: ParsedSpec) -> None:
        super().__init__(config, spec)
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call(self, operation_id: str, arguments: Mapping[str, object]) -> object:
        self.calls.append((operation_id, dict(arguments)))
        return {"answered": operation_id}


def _service(name: str = "petstore", *endpoints: ParsedEndpoint, **fields: object) -> _RecordingService:
    config = OpenAPIServiceConfig(name=name, spec_content="{}", **fields)  # type: ignore[arg-type]
    spec = ParsedSpec(title="Pets", base_url="https://pets.example.com", endpoints=list(endpoints or (_LIST, _GET)))
    return _RecordingService(config, spec)


class TestTheSkillOfAService:
    def test_it_is_a_skill_named_like_the_skill_of_an_mcp_server(self):
        (skill,) = build_openapi_skills([_service()], {})

        assert skill.name == "mcp_petstore_skill"
        assert skill.always is True
        assert skill.mcp is not None
        assert skill.mcp.server == "petstore"

    def test_its_functions_carry_the_names_every_gate_of_a_script_call_reads(self):
        (skill,) = build_openapi_skills([_service()], {})

        assert skill.mcp is not None
        assert skill.mcp.tools == ["mcp__petstore__listPets", "mcp__petstore__getPet"]
        assert skill.mcp.inline_functions == ["listPets", "getPet"]

    def test_a_script_names_a_function_by_its_operation(self):
        (skill,) = build_openapi_skills([_service()], {})

        assert McpSkillSet.of([skill]).resolve_tool("mcp_petstore_skill", "getPet") == "mcp__petstore__getPet"

    def test_its_config_carries_the_longest_call_the_service_may_take(self):
        service = _service(request_timeout=7, max_retries=1)

        (skill,) = build_openapi_skills([service], {})

        assert skill.mcp is not None
        assert skill.mcp.config == [{"name": "petstore", "type": "openapi", "execute_timeout": 21}]
        assert service.call_budget_seconds == 21

    def test_the_catalog_line_names_the_kind_unless_the_user_wrote_one(self):
        (generated,) = build_openapi_skills([_service()], {})
        (written,) = build_openapi_skills([_service(description="Our pet store")], {})

        assert generated.description.startswith("OpenAPI petstore: List pets")
        assert written.description == "Our pet store"

    def test_the_function_list_gives_each_signature_and_the_shape_of_the_answer(self):
        (skill,) = build_openapi_skills([_service()], {})

        content = mcp_skill_generator.generate_skill_content(skill)

        assert "- listPets(*, limit?:integer) -> array<object{id:integer,name?:string}>" in content
        assert "- getPet(*, id:string)" in content
        assert "/mcp/mcp_petstore_skill/<function_name>.md" in content

    def test_the_function_page_documents_the_parameters_and_the_returned_shape(self):
        (skill,) = build_openapi_skills([_service()], {})

        page = mcp_skill_generator.generate_tool_doc(skill, "listPets")

        assert "### limit (optional)" in page
        assert "array<object{id:integer,name?:string}>" in page


class TestNamesThatCollide:
    def test_a_name_an_mcp_server_already_holds_gets_a_number(self):
        (skill,) = build_openapi_skills([_service()], {"mcp_petstore_skill": "petstore"})

        assert skill.name == "mcp_petstore_2_skill"

    def test_two_services_that_fold_to_one_name_both_stay_callable(self):
        first, second = build_openapi_skills([_service("pet-store"), _service("pet_store")], {})

        assert (first.name, second.name) == ("mcp_pet_store_skill", "mcp_pet_store_2_skill")

    async def test_operations_that_fold_to_one_function_keep_the_first(self, caplog: pytest.LogCaptureFixture):
        twin = ParsedEndpoint(operation_id="get_pet", method="GET", path="/twin", summary="A twin")
        dotted = ParsedEndpoint(operation_id="get.pet", method="GET", path="/dotted", summary="Dotted")
        service = _service("petstore", twin, dotted)

        with caplog.at_level(logging.WARNING):
            (skill,) = build_openapi_skills([service], {})

        assert skill.mcp is not None and skill.mcp.invoker is not None
        assert skill.mcp.tools == ["mcp__petstore__get_pet"]
        description = str(skill.mcp.tool_schemas["mcp__petstore__get_pet"]["description"])
        assert "/twin" in description and "/dotted" not in description
        await skill.mcp.invoker("mcp__petstore__get_pet", {})
        assert service.calls == [("get_pet", {})]
        assert "share the script name 'mcp__petstore__get_pet'" in caplog.text


class TestWhatAnswersTheCalls:
    async def test_a_call_reaches_the_operation_the_function_stands_for(self):
        service = _service()
        (skill,) = build_openapi_skills([service], {})
        assert skill.mcp is not None and skill.mcp.invoker is not None

        answer = await skill.mcp.invoker("mcp__petstore__getPet", {"id": "7"})

        assert answer == {"answered": "getPet"}
        assert service.calls == [("getPet", {"id": "7"})]

    async def test_each_skill_answers_through_its_own_service(self):
        first, second = _service("alpha"), _service("beta")
        alpha, beta = build_openapi_skills([first, second], {})
        assert alpha.mcp is not None and alpha.mcp.invoker is not None
        assert beta.mcp is not None and beta.mcp.invoker is not None

        await beta.mcp.invoker("mcp__beta__listPets", {})

        assert first.calls == []
        assert second.calls == [("listPets", {})]
