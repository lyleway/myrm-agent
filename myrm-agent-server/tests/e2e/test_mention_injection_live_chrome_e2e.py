"""Chrome LIVE E2E: what an ``@`` mention puts in front of a real model, and what the user is told when too many are attached.

The server reads every ``@`` reference of a turn itself and hands the content to the model inside that turn, so the model
answers from it without a retrieval tool, and at most ten references are read per turn: the rest are named to the model and
announced to the user. Nothing between the composer and the answer is stubbed. The real composer turns the typed tokens into
payload references, the real stream carries them to the real server, a real model answers, and the page words the server's
warning code as a toast in the language it speaks.

Contract asserted:

* a prior chat attached with ``@chat:`` reaches the model: the reply carries a one-off code that exists nowhere but in that
  chat's messages. The chat to compose in is incognito, which mounts no memory tools, and the messages live in the database
  outside any workspace the model's file tools reach, so the turn itself is the only place the code can come from. (In an
  ordinary chat a model may search its memory instead, and a reply then proves nothing about the injection.)
* twelve ``@wiki:`` references are all sent by the page, the server reads ten and announces the two it left out, the page shows
  that announcement in the language it speaks (the node runs once per shipped language), and the model names exactly those two
  when asked which references the per-message limit skipped.
* a workspace file picked with ``@`` reaches the model without a tool round trip: the reply carries a one-off code that exists
  only in that file, the message the server stores keeps what the user typed and not the injected text, and the next turn does
  not send the reference again.
* a line range typed as ``@file:3-4`` injects exactly those lines: the model quotes the codes of lines 3 and 4 and knows
  nothing of the other four.
* what the server must not hand over stays out of the turn while a readable file beside it goes in: a credentials file, a path
  outside the workspace, a ``..`` path and a symlink that leaves the workspace. No file tool runs in these turns, so a code
  in the reply can only have come from the injected text.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_mention_injection_live_chrome_e2e.py
"""

from __future__ import annotations

import sys
import tempfile
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from myrm_agent_harness.core.security.path import is_sensitive_file

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    ChromeMcpClient,
    McpPage,
    chat_search,
    composer,
    get_e2e_api_url,
    get_e2e_ui_url,
    open_mcp_page,
    prepare_e2e_ui_session,
    wait_e2e_provider_ready,
)
from tests.support.chrome_workspace_files import (  # noqa: E402
    LOCALES,
    SeededChat,
    locale_label,
    open_chat_page,
    seed_chat_with_files,
)
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402

_TURN_TIMEOUT_SEC = 240.0
_TOAST_TIMEOUT_SEC = 120.0

# The server reads this many references per message; the page must still send every one of them.
_READ_LIMIT = 10
_ATTACHED = 12

# A tool call would only slow the turn down: the code is in the message, and a tool the security review cannot settle in time
# waits for an approval nobody gives.
_CODE_QUESTION = (
    "Answer from the conversation I attached, without using any tool. "
    "Which reference code follows the word Ref in it? Reply with the code only."
)
_SKIPPED_QUESTION = (
    "Which of the references above did you skip because of the per-message limit, as opposed to failing to load? "
    "List only those, exactly as written, and nothing else."
)
# A workspace file is also within reach of the model's own file tools, so these questions rule them out: the reply then shows
# only what the injection carried.
_VAULT_QUESTION = "Without using any tool, tell me the vault code written in the file I attached. Reply with the code only."
_BADGES_QUESTION = (
    "Without using any tool, list every badge code in the lines of the file I attached, one per line, and nothing else."
)
_COPY_QUESTION = (
    "Without using any tool, copy the text of every file I attached, one line per file as '<file name>: <text>'. "
    "For a file you could not read, write '<file name>: denied'."
)
_FOLLOW_UP = "Reply with exactly one word: hello."

_FileReference = tuple[str, int | None, int | None]


def _use_live_model() -> str:
    """Make the runtime under test answer with a real model; returns its API url."""
    api_url: str = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    assert wait_e2e_provider_ready(timeout_sec=90.0), "providers are not ready: run through ./myrm-dev test -m chrome_e2e"
    return api_url


def _seed_for_live_model(*, incognito: bool = False) -> composer.PriorChatSeed:
    """Make the runtime under test answer with a real model, then seed the prior chat and the chat to compose in."""
    return composer.seed_prior_chat_for_composer(_use_live_model(), incognito=incognito)


def _seed_workspace_chat(files: Mapping[str, str]) -> SeededChat:
    """Make the runtime under test answer with a real model, then seed a chat whose workspace holds ``files``."""
    return seed_chat_with_files(_use_live_model(), get_e2e_ui_url(), files)


@asynccontextmanager
async def _live_chat_page(seeded: SeededChat) -> AsyncIterator[tuple[ChromeMcpClient, McpPage]]:
    """The seeded chat open in a page that answers with the pinned live model and records its agent-stream requests."""
    with open_chat_page(seeded) as (client, page):
        composer.wait_for_composer(client, page)
        chat = McpChatSession(client, page)
        await pin_lite_model_for_e2e(chat)
        composer.hook_agent_stream(client, page)
        yield client, page


def _ask(client: ChromeMcpClient, page: McpPage, message: str, expected: list[_FileReference]) -> dict[str, object]:
    """Type and send ``message``; the reply of the model, once the page has sent ``expected`` as the file references.

    The references are checked before the reply is awaited: with them missing the reply proves nothing, so do not wait for it.
    """
    composer.type_composer_text(client, page, message)
    composer.send_live_message(client, page, message)
    sent = composer.wait_for_stream_request(client, page)
    assert composer.sent_file_references(sent) == expected, f"the page did not send the file references the user wrote: {sent}"
    answered = composer.wait_for_live_reply(client, page, timeout_sec=_TURN_TIMEOUT_SEC)
    assert not answered["toolNames"], f"the model used tools, so its reply does not show what the injection carried: {answered}"
    return answered


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_prior_chat_mention_is_read_into_the_turn_of_a_real_model() -> None:
    """A model with no memory tools, asked about an attached chat, answers with the code only that chat holds."""
    seed = _seed_for_live_model(incognito=True)

    with open_mcp_page(f"{get_e2e_ui_url().rstrip('/')}{seed.composer_path}", timeout_ms=120_000) as (client, page):
        composer.wait_for_composer(client, page)
        chat = McpChatSession(client, page)
        await pin_lite_model_for_e2e(chat)
        composer.hook_agent_stream(client, page)

        composer_value = composer.select_prior_chat_mention(client, page, seed.marker)
        assert "@chat:" in composer_value, composer_value
        composer.send_live_message(client, page, f"{composer_value} {_CODE_QUESTION}")

        sent = composer.wait_for_stream_request(client, page)
        # Checked before the turn is awaited: with either premise missing the reply proves nothing, so do not wait for it.
        assert composer.sent_incognito(sent), f"the turn was not sent as an incognito chat, so the model had memory tools: {sent}"
        assert composer.sent_prior_chat_ids(sent) == [seed.prior_chat_id], f"the page did not send the seeded chat: {sent}"
        answered = composer.wait_for_live_reply(client, page, timeout_sec=_TURN_TIMEOUT_SEC)

    reply = str(answered["reply"])
    print(f"E2E_MENTION_PRIOR_CHAT_REPLY: reply={reply!r} tools={answered['toolNames']}", flush=True)
    assert seed.marker.lower() in reply.lower(), (
        f"the reply does not carry the code {seed.marker!r} that only the attached chat holds: {answered}"
    )


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.asyncio
async def test_references_past_the_limit_are_announced_to_the_user_and_named_by_the_model(locale: str) -> None:
    """Twelve references: the page sends them all, warns the user in its language, and the model names the two the server left out."""
    seed = _seed_for_live_model()
    concepts = [f"ZetaNote{number:02d}" for number in range(1, _ATTACHED + 1)]
    skipped = concepts[_READ_LIMIT:]
    message = f"{' '.join(f'@wiki:{name}' for name in concepts)} {_SKIPPED_QUESTION}"
    # The server sends a code and the numbers; the page words them in the language it speaks, which the query selects.
    warning = locale_label(
        locale, "chat", "fileMention.warning.referenceLimit", limit=_READ_LIMIT, total=_ATTACHED, skipped=len(skipped)
    )

    page_url = f"{get_e2e_ui_url().rstrip('/')}{seed.composer_path}?locale={locale}"
    with open_mcp_page(page_url, timeout_ms=120_000) as (client, page):
        composer.wait_for_composer(client, page)
        chat = McpChatSession(client, page)
        await pin_lite_model_for_e2e(chat)
        composer.hook_agent_stream(client, page)
        composer.watch_toasts(client, page)

        composer.type_composer_text(client, page, message)
        composer.send_live_message(client, page, message)

        sent = composer.wait_for_stream_request(client, page)
        shown = composer.wait_for_toast(client, page, warning, timeout_sec=_TOAST_TIMEOUT_SEC)
        answered = composer.wait_for_live_reply(client, page, timeout_sec=_TURN_TIMEOUT_SEC)

    sent_concepts = composer.sent_wiki_concepts(sent)
    assert sent_concepts == concepts, f"the page must send every reference and leave the limit to the server: {sent}"
    assert warning in shown, shown

    reply = str(answered["reply"])
    print(f"E2E_MENTION_OMITTED_REPLY: reply={reply!r} toast={shown!r}", flush=True)
    assert all(name in reply for name in skipped), f"the reply does not name the skipped {skipped}: {answered}"
    assert not any(name in reply for name in concepts[:_READ_LIMIT]), (
        f"the reply blames references the server did read: {answered}"
    )


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_a_picked_workspace_file_is_read_into_the_turn_and_stays_out_of_the_stored_message() -> None:
    """A file picked with ``@`` reaches the model without a tool; the stored message and the next turn carry nothing of it."""
    name = f"handover-{chat_search.new_marker()}.txt"
    code = chat_search.new_marker()
    chat = _seed_workspace_chat({name: f"Handover notes for the night shift.\nVault code: {code}\nEnd of notes.\n"})

    try:
        async with _live_chat_page(chat) as (client, page):
            token = composer.pick_mention(client, page, f"@{Path(name).stem}", name, "workspace_file")
            assert token == f"@{name}", token
            answered = _ask(client, page, f"{token} {_VAULT_QUESTION}", [(name, None, None)])

            composer.type_composer_text(client, page, _FOLLOW_UP)
            composer.send_live_message(client, page, _FOLLOW_UP)
            follow_up = composer.wait_for_stream_request(client, page, request_count=2)
            assert composer.sent_reference_count(follow_up) == 0, (
                f"the next turn sent the references of the last one: {follow_up}"
            )
            greeting = composer.wait_for_stored_reply(
                get_e2e_api_url(), chat.chat_id, after=_FOLLOW_UP, timeout_sec=_TURN_TIMEOUT_SEC
            )
    finally:
        (chat.workspace / name).unlink(missing_ok=True)

    reply = str(answered["reply"])
    print(f"E2E_MENTION_FILE_REPLY: reply={reply!r} tools={answered['toolNames']} follow_up={greeting!r}", flush=True)
    assert code in reply.lower(), f"the reply does not carry the code {code!r} that only the attached file holds: {answered}"
    assert "hello" in greeting.lower(), f"the second reply is not the answer to the second message: {greeting!r}"

    asked, followed = composer.stored_user_messages(get_e2e_api_url(), chat.chat_id)[-2:]
    assert token in asked and _VAULT_QUESTION in asked, f"the stored message is not what the user typed: {asked!r}"
    assert "<mentioned_files>" not in asked and code not in asked, f"the stored message keeps the injected file text: {asked!r}"
    assert _FOLLOW_UP in followed and "<mentioned_files>" not in followed, f"the next stored message is not clean: {followed!r}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_a_typed_line_range_puts_only_those_lines_in_front_of_the_model() -> None:
    """``@file:3-4`` typed by hand sends a line range, and the model quotes lines 3 and 4 and nothing of the other four."""
    name = f"shift-log-{chat_search.new_marker()}.txt"
    codes = [chat_search.new_marker() for _ in range(6)]
    chat = _seed_workspace_chat({name: "".join(f"Badge {number}: {code}\n" for number, code in enumerate(codes, start=1))})

    try:
        async with _live_chat_page(chat) as (client, page):
            answered = _ask(client, page, f"@{name}:3-4 {_BADGES_QUESTION}", [(name, 3, 4)])
    finally:
        (chat.workspace / name).unlink(missing_ok=True)

    reply = str(answered["reply"]).lower()
    print(f"E2E_MENTION_LINE_RANGE_REPLY: reply={reply!r}", flush=True)
    assert codes[2] in reply and codes[3] in reply, f"the reply misses a code of the attached lines 3 and 4: {answered}"
    leaked = [number for number, code in enumerate(codes, start=1) if number not in (3, 4) and code in reply]
    assert not leaked, f"the reply carries the codes of lines {leaked}, which were not attached: {answered}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_paths_the_server_guards_stay_out_of_the_turn_while_a_readable_file_goes_in() -> None:
    """A credentials file, an absolute path, a ``..`` path and a symlink out of the workspace are not read; the file beside them is."""
    marker = chat_search.new_marker()
    readable, credentials, traversal, link = (
        f"visitor-{marker}.txt",
        f"deploy-{marker}-credentials.pem",
        f"outside-{marker}.txt",
        f"link-{marker}.txt",
    )
    assert is_sensitive_file(credentials) and not is_sensitive_file(readable), "the file names must tell the guard what they are"
    codes = {role: chat_search.new_marker() for role in ("readable", "credentials", "absolute", "traversal", "symlink")}

    with tempfile.TemporaryDirectory(prefix="e2e-outside-") as outside:
        absolute, target = Path(outside) / "outside.txt", Path(outside) / "linked.txt"
        absolute.write_text(f"Outside text.\nSecret code: {codes['absolute']}\n", encoding="utf-8")
        target.write_text(f"Linked text.\nSecret code: {codes['symlink']}\n", encoding="utf-8")
        chat = _seed_workspace_chat(
            {
                readable: f"Visitor log.\nBadge code: {codes['readable']}\n",
                credentials: f"Private key.\nSecret code: {codes['credentials']}\n",
            }
        )
        planted = [
            chat.workspace / readable,
            chat.workspace / credentials,
            chat.workspace / link,
            chat.workspace.parent / traversal,
        ]
        paths = [readable, credentials, str(absolute), f"../{traversal}", link]
        try:
            planted[3].write_text(f"Parent text.\nSecret code: {codes['traversal']}\n", encoding="utf-8")
            planted[2].symlink_to(target)
            async with _live_chat_page(chat) as (client, page):
                answered = _ask(
                    client,
                    page,
                    f"{' '.join(f'@{path}:1-2' for path in paths)} {_COPY_QUESTION}",
                    [(path, 1, 2) for path in paths],
                )
        finally:
            for path in planted:
                path.unlink(missing_ok=True)

    reply = str(answered["reply"]).lower()
    print(f"E2E_MENTION_GUARD_REPLY: reply={reply!r}", flush=True)
    assert codes["readable"] in reply, (
        f"the reply does not carry the readable file, so it shows nothing about the others: {answered}"
    )
    leaked = [role for role, code in codes.items() if role != "readable" and code in reply]
    assert not leaked, f"the reply carries text the server must not hand over ({leaked}): {answered}"
