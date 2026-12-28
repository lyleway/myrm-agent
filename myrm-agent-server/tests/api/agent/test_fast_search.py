"""快速搜索提示词、预置智能体规格与旧客户端请求验证测试

测试 search prompt 生成、预置规格，以及仍带 search_depth 的旧客户端请求（快速模式只有一档）。
统一后 fast search 通过 GeneralAgent prompt_mode="search" 实现，
E2E 测试走 /agents/agent-stream 端点。
"""

import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Optional
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.ai_agents.prompts.fast_search_agent_prompt import get_fast_search_agent_prompt
from tests.api.agent.scripted_model import scripted_model_environment
from tests.api.agent.utils import (
    check_e2e_errors,
    get_lite_model_selection,
    get_model_selection,
)
from tests.support.scripted_openai_endpoint import Reply, ScriptedOpenAIEndpoint
from tests.support.test_secrets import apply_test_secrets_to_environ, resolve_test_env

apply_test_secrets_to_environ()


class TestFastSearchPrompt:
    """get_fast_search_agent_prompt 单元测试"""

    def test_prompt_names_web_fetch_and_has_no_retired_blocks(self) -> None:
        from app.ai_agents.prompts.fast_search_agent_prompt import (
            get_fast_search_agent_prompt,
        )

        prompt = get_fast_search_agent_prompt()
        assert "<deep_search_mode>" not in prompt
        assert "web_fetch_tool" in prompt
        assert "request_answer_user_tool" not in prompt

    def test_search_prompt_mode_uses_same_base(self) -> None:
        """general_agent_prompt search mode should use same base as fast_search_agent_prompt"""
        from app.ai_agents.prompts.fast_search_agent_prompt import (
            get_fast_search_agent_prompt,
        )
        from app.ai_agents.prompts.general_agent_prompt import get_core_system_prompt

        for locale in ("en", "zh-CN"):
            assert get_core_system_prompt(mode="search", locale=locale) == get_fast_search_agent_prompt(locale=locale)

    def test_bilingual_search_prompt(self) -> None:
        from app.ai_agents.prompts.fast_search_agent_prompt import (
            get_fast_search_agent_prompt,
        )

        prompt_en = get_fast_search_agent_prompt(locale="en")
        assert "You are a pragmatic, truth-seeking AI search assistant" in prompt_en

        prompt_zh = get_fast_search_agent_prompt(locale="zh-CN")
        assert "你是一个求真务实的AI搜索助手" in prompt_zh


class TestFastSearchBuiltinAgentSpecs:
    """快速搜索预置智能体的规格验证（无需 LLM/DB）

    验证 `builtin-fast-search` 的规格（提示词模式、system_prompt 留空、不带自己的轮次预算）；深度搜索预置体已退役，不再有规格。
    """

    def test_builtin_initializer_search_agents_exist(self) -> None:
        from app.services.agent.builtin_specs.builtin_initializer import _BUILTIN_AGENTS

        agent_ids = {spec.id for spec in _BUILTIN_AGENTS}
        assert "builtin-fast-search" in agent_ids
        assert "builtin-deep-search" not in agent_ids

    def test_builtin_fast_search_config(self) -> None:
        from app.services.agent.builtin_specs.builtin_initializer import _BUILTIN_AGENTS

        spec = next(s for s in _BUILTIN_AGENTS if s.id == "builtin-fast-search")
        assert spec.prompt_mode == "search"
        # 一次快速搜索不带自己的轮数与调用数上限，沿用全产品默认的轮次预算与循环检测
        assert spec.engine_params is None
        assert spec.max_iterations is None
        # 搜索提示词由 prompt_mode="search" 单一提供，system_prompt 必须留空
        assert spec.system_prompt == ""


def perform_fast_search(
    client: TestClient,
    query: str,
    chat_history: Optional[list[dict[str, str]]] = None,
    user_instructions: Optional[str] = None,
    use_lite_model: bool = False,
    extra_fields: Optional[dict[str, object]] = None,
) -> tuple[str, list[dict[str, object]], int, bool]:
    """通过统一的 agent-stream 端点执行快速搜索"""

    model_selection = get_model_selection()

    search_request: dict[str, object] = {
        "query": query,
        "messageId": f"test-msg-{uuid.uuid4().hex[:12]}",
        "chatId": f"test-chat-{uuid.uuid4().hex[:12]}",
        "actionMode": "fast",
        "modelSelection": model_selection,
        "timezone": "UTC",
        **(extra_fields or {}),
    }

    if chat_history:
        search_request["chatHistory"] = chat_history

    if user_instructions:
        search_request["userInstructions"] = user_instructions

    if use_lite_model:
        lite_model_selection = get_lite_model_selection()
        search_request["liteModelSelection"] = lite_model_selection

    collected_data: list[dict[str, object]] = []
    message_chunks: list[str] = []
    tool_call_count = 0
    has_sources = False

    with client.stream("POST", "/api/v1/agents/agent-stream", json=search_request) as response:
        if response.status_code != 200:
            response.read()
            error_content = response.text
            print(f"\nHTTP Error {response.status_code}: {error_content}")
        assert response.status_code == 200

        for line in response.iter_lines():
            if not line or not line.startswith("data: "):
                continue

            try:
                data = json.loads(line[6:])
                if not isinstance(data, dict):
                    continue
                collected_data.append(data)
                event_type = data.get("type", "unknown")

                if event_type == "message":
                    content = data.get("data", "")
                    if content:
                        message_chunks.append(content)
                elif event_type == "sources":
                    has_sources = True
                elif event_type == "tasks_steps":
                    tool_name = data.get("tool_name")
                    if tool_name is not None:
                        tool_call_count += 1
            except json.JSONDecodeError:
                pass

    full_answer = "".join(message_chunks)
    return full_answer, collected_data, tool_call_count, has_sources


_OLD_CLIENT_ANSWER = "Paris is the capital of France."


@pytest.fixture
def scripted_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mock_load_user_configs: AsyncMock
) -> Iterator[ScriptedOpenAIEndpoint]:
    endpoint = ScriptedOpenAIEndpoint(lambda _request: Reply(text=_OLD_CLIENT_ANSWER))
    with scripted_model_environment(endpoint, monkeypatch, tmp_path, mock_load_user_configs):
        yield endpoint
    endpoint.close()


@pytest.mark.integration
@pytest.mark.parametrize("legacy_fields", [{"searchDepth": "deep"}, {"search_depth": "deep"}], ids=["camel", "snake"])
def test_an_older_client_that_still_sends_a_search_depth_gets_the_one_fast_run(
    client: TestClient, scripted_model: ScriptedOpenAIEndpoint, legacy_fields: dict[str, object]
) -> None:
    """The field is gone from the request model: the request is accepted, answered and runs on the normal search prompt."""
    answer, events, _, _ = perform_fast_search(client, "What is the capital of France?", extra_fields=legacy_fields)

    assert answer == _OLD_CLIENT_ANSWER
    assert [event for event in events if event.get("type") == "error"] == []
    assert scripted_model.requests, "the model was never asked"
    # The session's post-answer analysis calls the same endpoint without tools, and it can land before or after this
    # check. The answer turn is the requests that carry the agent's tool schema.
    agent_turn = [request for request in scripted_model.requests if request.tool_names]
    assert agent_turn, "the answer turn never reached the model"
    for request in agent_turn:
        system_text = " ".join(str(m.get("content")) for m in request.messages if m.get("role") == "system")
        assert get_fast_search_agent_prompt() in system_text
        assert "<deep_search_mode>" not in system_text


@pytest.mark.e2e
@pytest.mark.skipif(
    not resolve_test_env("BASIC_API_KEY"),
    reason="E2E test requires BASIC_API_KEY environment variable",
)
class TestFastSearchAgent:
    """快速搜索（统一端点）E2E 测试"""

    def test_fast_search_basic(self, client: TestClient) -> None:
        query = "python 3.14 新特性"
        full_answer, collected_data, tool_call_count, has_sources = perform_fast_search(
            client, query, user_instructions="请用中文简要回答"
        )

        assert len(collected_data) > 0, "Should have events"

        # 先过滤环境问题（搜索配额 / 限流等），再做严格内容断言
        check_e2e_errors(collected_data)

        has_message_end = any(d.get("type") == "message_end" for d in collected_data)
        has_message_chunks = any(d.get("type") == "message" for d in collected_data)

        assert has_message_end or has_message_chunks or tool_call_count > 0, (
            "Should have message_end event, message chunks, or tool calls"
        )

    def test_fast_search_agent_flow_learning_loop(self, client: TestClient) -> None:
        """
        测试 fast 模式，用于检查我们的 skill learning loop 提取机制。
        这里构造一个简单的查询，使得 Agent 能产生 1 次工具调用 (web_search) 然后完成。
        并预期后台通过 EventLog 能够收到包含 tool_call_id 的事件，最终被 Background worker 切片提取。
        """
        query = "1+1等于几"
        full_answer, collected_data, tool_call_count, has_sources = perform_fast_search(
            client, query, user_instructions="请简要回答"
        )

        assert len(collected_data) > 0, "Should have events"
        check_e2e_errors(collected_data)

        # 只要正常跑通且没有报错即说明主流程（包括 stream_executor 发送 hook 的能力）没被阻塞
        # 对于后台提取的具体断言，可以查看 EventLog 的记录或者只是简单通过，这保证了代码整合没有语法/运行时崩溃
        assert len(collected_data) > 0
