"""Chrome E2E (Lane-C): ``@url:`` references typed in the composer that the model must not, or cannot, read.

The server never reads the page while it builds the user's message: it tells the model where the page is and how to read
it, so every read is a web_fetch_tool call that the tool's own policy judges. The model is scripted here, so these nodes
test what the product does with a reference and not a model's wording (``test_url_mention_live_chrome_e2e`` runs a real
model through the same references).

- two references to cloud metadata addresses (a public one, and one in a range the local policy leaves unjudged): the model
  asks web_fetch_tool for both, the SSRF policy refuses both before any connection is made, the model is told neither was
  read, and no source is stored or shown
- a reference in a message to an agent that holds no net_fetch capability: the model is told the page was not read instead
  of being pointed at a tool the agent lacks, and no step or source is left
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.scripted_web_fetch_model import WEB_FETCH_TOOL, FetchPlan, ScriptedWebFetchModel
from tests.support.url_mention_chat_e2e import assert_stored_message_is_what_was_typed, read_sent_request, sent_urls
from tests.support.web_fetch_chat_e2e import WebFetchChat, print_turn_evidence, split_delivery, step_urls

# Azure WireServer is a public address and Alibaba's endpoint sits in the CGNAT range: only the named list stops them.
_METADATA_URLS = ("http://168.63.129.16/machine/", "http://100.100.100.200/latest/meta-data/")
_METADATA_PROMPT = f"@url:{_METADATA_URLS[0]} @url:{_METADATA_URLS[1]} 这两个地址分别返回什么？读不到请如实说明原因。"
# What the policy logs when it refuses a request: it is the policy's verdict, not a failed connection, that ended the fetch.
_REFUSED = "SSRF blocked request: "

_PAGE = "https://example.com/"
_NO_FETCH_QUESTION = "这个页面的标题是什么？"
_NO_FETCH_PROMPT = f"@url:{_PAGE} {_NO_FETCH_QUESTION}"
# The two fragments the server writes for a reference: the pointer at the tool, and the statement that the page was not read.
_POINTS_AT_TOOL = "Read it with web_fetch_tool"
_NOT_READ = f"web_fetch_tool is disabled for this agent, so {_PAGE} was not read"


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_url_mentions_of_cloud_metadata_addresses_are_refused_by_the_fetch_policy_and_leave_no_source(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    plan = FetchPlan(urls=_METADATA_URLS, answer="Neither address could be read.")
    with ScriptedWebFetchModel(plan) as model:
        chat = WebFetchChat(tmp_path, e2e_resource_ledger, "e2eurlmeta")
        turn = chat.send(_METADATA_PROMPT, hook_stream=True, inspect=read_sent_request)
        backend_log = chat.backend_log(400)
    print_turn_evidence("URL_MENTION_METADATA", turn)

    assert sent_urls(turn) == list(_METADATA_URLS), turn.seen["sent"]

    # One call named both addresses, and the policy refused each of them without a connection.
    assert any(set(step_urls(step)) == set(_METADATA_URLS) for step in turn.steps), turn.steps
    for url in _METADATA_URLS:
        assert f"{_REFUSED}{url}" in backend_log, f"the policy did not refuse {url}: {backend_log[-1500:]}"

    # The model was told which addresses could not be read, and nothing is a source, stored or shown.
    _, failed = split_delivery(model.tool_texts[-1])
    assert all(url in failed for url in _METADATA_URLS), (
        f"the model was not told what could not be read: {model.tool_texts[-1][:600]!r}"
    )
    assert turn.sources == [] and turn.page["sources"] == [], (turn.sources, turn.page["sources"])

    assert_stored_message_is_what_was_typed(turn, _METADATA_PROMPT)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_url_mention_for_an_agent_without_net_fetch_is_not_pointed_at_a_tool_it_lacks(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    # The plan is never followed: the agent offers the model no web_fetch_tool, so the model only answers.
    plan = FetchPlan(urls=(_PAGE,), answer="The page was not read.")
    with ScriptedWebFetchModel(plan) as model:
        chat = WebFetchChat(tmp_path, e2e_resource_ledger, "e2eurloff", capabilities=("file_read",))
        turn = chat.send(_NO_FETCH_PROMPT, hook_stream=True, inspect=read_sent_request)
    print_turn_evidence("URL_MENTION_NO_FETCH", turn)

    # The composer still sent the typed token as a reference: it is the server that knows this agent cannot fetch.
    assert sent_urls(turn) == [_PAGE], turn.seen["sent"]

    # The agent never had web_fetch_tool, and no page was read: no step, no source.
    assert all(WEB_FETCH_TOOL not in request.tool_names for request in model.requests), [
        sorted(request.tool_names) for request in model.requests
    ]
    assert turn.steps == [] and turn.sources == [] and turn.page["sources"] == [], (
        turn.steps,
        turn.sources,
        turn.page["sources"],
    )

    # The message the model was given says the page was not read, and points at no tool. The analysis after the turn quotes
    # that same message and offers no tools, so only the agent's calls (the ones that offer tools) are read.
    given = [
        request.last_user_text
        for request in model.requests
        if request.tool_names and _NO_FETCH_QUESTION in request.last_user_text
    ]
    assert any(_NOT_READ in text for text in given), f"the model was not told the page was not read: {given!r}"
    assert not any(_POINTS_AT_TOOL in text for text in given), f"the model was pointed at a tool the agent lacks: {given!r}"

    assert_stored_message_is_what_was_typed(turn, _NO_FETCH_PROMPT)
