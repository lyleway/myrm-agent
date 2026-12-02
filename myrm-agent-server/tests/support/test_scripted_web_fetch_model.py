"""The scripted web_fetch model: it reads the planned pages, cites the pages that came back, reads again when none came back, and answers a follow-up from history."""

from __future__ import annotations

import json
import urllib.request

from tests.support.scripted_web_fetch_model import WEB_FETCH_TOOL, FetchPlan, ScriptedWebFetchModel

_PLAN = FetchPlan(
    urls=("https://example.com/", "https://example.org/"),
    answer="Both pages are titled Example Domain.",
    follow_up=("what was the title", "Example Domain"),
)
_PAGES = "【1】 Example Domain (https://example.com/)\n\nText.\n\n【2】 Example Domain (https://example.org/)\n\nText.\n\n"
_CALL = {"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function"}]}


def _ask(model: ScriptedWebFetchModel, messages: list[dict[str, object]], *, offering_tool: bool = True) -> dict[str, object]:
    tools = [{"type": "function", "function": {"name": WEB_FETCH_TOOL, "parameters": {}}}] if offering_tool else []
    body = json.dumps({"messages": messages, "tools": tools, "stream": False}).encode()
    request = urllib.request.Request(
        f"{model.base_url}/chat/completions", data=body, headers={"content-type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - the scripted endpoint on loopback
        message = json.loads(response.read())["choices"][0]["message"]
    assert isinstance(message, dict)
    return message


def test_it_reads_the_planned_pages_in_one_call_before_anything_came_back() -> None:
    with ScriptedWebFetchModel(_PLAN) as model:
        message = _ask(model, [{"role": "user", "content": "read the pages"}])

    (call,) = message["tool_calls"]
    assert call["function"]["name"] == WEB_FETCH_TOOL
    assert json.loads(call["function"]["arguments"])["urls"] == ["https://example.com/", "https://example.org/"]


def test_it_cites_every_page_the_tool_delivered_and_remembers_what_it_was_handed() -> None:
    with ScriptedWebFetchModel(_PLAN) as model:
        history = [{"role": "user", "content": "read the pages"}, _CALL, {"role": "tool", "content": _PAGES}]
        message = _ask(model, history)
        # A helper call of the chat (its title, say) arrives later and carries no tool result.
        _ask(model, [{"role": "user", "content": "name this chat"}], offering_tool=False)

        assert model.tool_texts == [_PAGES]

    assert message["content"] == "Both pages are titled Example Domain. 【1】 【2】"


def test_a_read_that_delivered_no_page_cites_nothing() -> None:
    with ScriptedWebFetchModel(_PLAN) as model:
        failed = "[web_fetch]: Could not retrieve content from the requested URL(s): https://example.com/"
        message = _ask(model, [{"role": "user", "content": "read"}, _CALL, {"role": "tool", "content": failed}])

    assert message["content"] == _PLAN.answer


def test_a_read_that_delivered_no_page_is_read_again_once_with_the_retry_urls() -> None:
    plan = FetchPlan(urls=_PLAN.urls, answer="Read.", retry_urls=("https://example.com/",))
    denied = "Tool execution denied by security policy: Domain 'example.org' is blocked by policy"
    first = [{"role": "user", "content": "read"}, _CALL, {"role": "tool", "content": denied}]
    with ScriptedWebFetchModel(plan) as model:
        retried = _ask(model, first)
        answered = _ask(model, [*first, _CALL, {"role": "tool", "content": _PAGES}])

    (call,) = retried["tool_calls"]
    assert json.loads(call["function"]["arguments"])["urls"] == ["https://example.com/"]
    assert answered["content"] == "Read. 【1】 【2】"


def test_a_read_that_delivered_pages_is_not_read_again_even_when_a_retry_is_planned() -> None:
    plan = FetchPlan(urls=_PLAN.urls, answer="Read.", retry_urls=("https://example.com/",))
    with ScriptedWebFetchModel(plan) as model:
        message = _ask(model, [{"role": "user", "content": "read"}, _CALL, {"role": "tool", "content": _PAGES}])

    assert message["content"] == "Read. 【1】 【2】"
    assert "tool_calls" not in message


def test_a_follow_up_is_answered_from_history_without_another_read() -> None:
    with ScriptedWebFetchModel(_PLAN) as model:
        history = [
            {"role": "user", "content": "read the pages"},
            _CALL,
            {"role": "tool", "content": _PAGES},
            {"role": "assistant", "content": "Both pages are titled Example Domain. 【1】 【2】"},
            {"role": "user", "content": "what was the title of the page you read?"},
        ]
        message = _ask(model, history)
        # A helper call after the turn quotes the question too, but it offers no tools and carries no tool result.
        quoting = "Analyze this conversation: user asked what was the title of the page you read?"
        _ask(model, [{"role": "user", "content": quoting}], offering_tool=False)

        assert model.tool_texts_before("what was the title") == [_PAGES]
        assert model.tool_texts_before("a question nobody asked") == []

    assert message["content"] == "Example Domain"
    assert "tool_calls" not in message


def test_a_call_that_offers_no_web_fetch_tool_gets_a_plain_reply() -> None:
    with ScriptedWebFetchModel(_PLAN) as model:
        message = _ask(model, [{"role": "user", "content": "name this chat"}], offering_tool=False)

    assert message["content"] == "ok"


def test_it_keeps_every_request_it_was_given_with_the_tools_each_one_offered() -> None:
    with ScriptedWebFetchModel(_PLAN) as model:
        _ask(model, [{"role": "user", "content": "read the pages"}])
        _ask(model, [{"role": "user", "content": "name this chat"}], offering_tool=False)

        assert [request.last_user_text for request in model.requests] == ["read the pages", "name this chat"]
        assert [WEB_FETCH_TOOL in request.tool_names for request in model.requests] == [True, False]
