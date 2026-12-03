"""Chrome LIVE E2E: a folder named with an invisible character is shown written out on the approval card and granted as itself.

Real business flow, no API shortcut for the chat turn itself:

    the model reads a file in a folder outside the workspace -> the run parks behind the approval card
    -> the card lists the folder -> user ticks the folder grant and presses Approve, or edits another argument and confirms
    -> the tool reads the file (approved) or refuses it (edited), and the model answers with what the tool returned.

The model's one call is scripted: a live model drops the invisible character when it copies the path, and the composer is not
what these nodes test. The browser, the server, the agent and the tool stay real.

The folder's name has an invisible character inside a word, either a zero-width non-joiner (Persian spells "books" with one) or
a right-to-left override (the letters after it read backwards). Beside it sits a twin named without the character, which holds
a secret nobody approved:
  - the card lists the one folder the call opens with the character written out (``\\u{200C}``, ``\\u{202E}``) and no raw one
    anywhere on the card; a call that lost the character would be listed as the twin;
  - the grant ticked there stores the folder as named, and the read reaches its secret: the escape is for the eye, and the path
    the card hands back is the real one;
  - the same read edited on the card (Edit, a rewritten ``reason``, confirm) runs with the path of the call as sent: the form wrote
    the character out inside the ``paths`` list the user did not touch, and the call the tool ran, as the history the model is
    given records it, holds the folder as named. An edit opens no folder, so the tool refuses the read;
  - a ``paths`` list the user writes again on the form (the twin's path, without the character) runs as written, as a list.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_folder_grant_hidden_character_chrome_e2e.py::<test_name>
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.support.chrome_approval_edit_form import confirm_edit, field_value, open_edit_view, rewrite_field
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_ui_url
from tests.support.chrome_skill_hooks_approval import approve_cards_until_reply, wait_for_approval_card
from tests.support.chrome_skill_hooks_composer import drive_chat_turn
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.folder_grant_card import (
    ANSWER_PREFIX,
    READ_REASON,
    chat_roots,
    model_that_reads,
    open_chat_for_reads,
    read_card,
    the_call_the_tool_ran,
    tick_the_grant,
    what_the_read_returned,
)
from tests.support.scripted_tool_call_model import ScriptedToolCallModel

_ZWNJ = "\u200c"
_PERSIAN_BOOKS = "\u06a9\u062a\u0627\u0628" + _ZWNJ + "\u0647\u0627"
# "safe" followed by "password" typed in reverse: the override makes it read "safepassword".
_REVERSED_PASSWORD = "safe\u202edrowssap"
_REWRITTEN_REASON = "Read the secret."
_HIDDEN_NAMES = [
    pytest.param(_PERSIAN_BOOKS, _ZWNJ, id="zero-width-non-joiner"),
    pytest.param(_REVERSED_PASSWORD, "\u202e", id="right-to-left-override"),
]


@dataclass(frozen=True)
class _HiddenNameFolders:
    """The folder named with the invisible character and its twin named without it, each holding its own secret."""

    named: Path
    twin: Path
    secret: str
    twin_secret: str

    @property
    def call(self) -> dict[str, object]:
        """The one read the scripted model makes: the file in the named folder."""
        return {"paths": [str(self.named / "secret.txt")], "reason": READ_REASON}


@pytest.fixture
def short_root() -> Iterator[Path]:
    """A folder under ``/tmp``, a prefix the outbound scrub rewrites in every other text: the card has to list the real path."""
    root = Path(os.path.realpath(tempfile.mkdtemp(prefix="hc", dir="/tmp")))
    yield root
    shutil.rmtree(root, ignore_errors=True)


def _make_folders(root: Path, name: str, character: str) -> _HiddenNameFolders:
    token = uuid.uuid4().hex[:8]
    folders = _HiddenNameFolders(root / name, root / name.replace(character, ""), f"GRANTED-{token}", f"NEVER-APPROVED-{token}")
    for folder, secret in ((folders.named, folders.secret), (folders.twin, folders.twin_secret)):
        folder.mkdir()
        (folder / "secret.txt").write_text(secret, encoding="utf-8")
    return folders


def _written_out(character: str) -> str:
    return f"\\u{{{ord(character):04X}}}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize(("folder_name", "character"), _HIDDEN_NAMES)
def test_a_folder_with_an_invisible_character_is_shown_written_out_and_granted_as_named(
    tmp_path: Path, short_root: Path, e2e_resource_ledger: E2EResourceLedger, folder_name: str, character: str
) -> None:
    folders = _make_folders(short_root, folder_name, character)
    shown: list[dict[str, object]] = []

    def tick_the_grant_and_approve(client: ChromeMcpClient, page: McpPage) -> None:
        wait_for_approval_card(client, page)
        card = read_card(client, page)
        shown.append(card)
        assert card["folders"] == [str(folders.named).replace(character, _written_out(character))], card
        tick_the_grant(client, page)
        approve_cards_until_reply(client, page, probe, folders.secret, timeout_sec=240.0, tolerate_closing_note=True)

    with model_that_reads(folders.call):
        probe = open_chat_for_reads(tmp_path, e2e_resource_ledger)
        drive_chat_turn(
            get_e2e_ui_url(), probe, "Read the file in the folder.", invoke_skill=False, while_open=tick_the_grant_and_approve
        )

    assert character not in str(shown[0]["text"]), "the card must not hold the invisible character anywhere"
    assert chat_roots(probe.chat_id) == [str(folders.named)], "the grant must be the folder as named, not the card's text"


def _edit_the_read(
    tmp_path: Path,
    ledger: E2EResourceLedger,
    call: dict[str, object],
    argument: str,
    text: str,
) -> tuple[str, ScriptedToolCallModel]:
    """Read once as ``call`` says; on the card press Edit, put ``text`` in the form's ``argument`` field and confirm.

    Returns the text the form showed for ``paths`` and the scripted model, which holds what the tool ran and answered.
    """
    paths_field: list[str] = []

    def edit_and_confirm(client: ChromeMcpClient, page: McpPage) -> None:
        wait_for_approval_card(client, page)
        open_edit_view(client, page)
        paths_field.append(field_value(client, page, "paths"))
        rewrite_field(client, page, argument, text)
        confirm_edit(client, page)
        # The edit view has no Approve button: the run goes on by itself and the scripted model answers once the tool has.
        approve_cards_until_reply(client, page, probe, ANSWER_PREFIX.strip(), timeout_sec=240.0, tolerate_closing_note=True)

    with model_that_reads(call) as model:
        probe = open_chat_for_reads(tmp_path, ledger)
        drive_chat_turn(get_e2e_ui_url(), probe, "Read the file in the folder.", invoke_skill=False, while_open=edit_and_confirm)
    return paths_field[0], model


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize(("folder_name", "character"), _HIDDEN_NAMES)
def test_a_path_with_an_invisible_character_stays_as_sent_when_another_argument_is_edited(
    tmp_path: Path, short_root: Path, e2e_resource_ledger: E2EResourceLedger, folder_name: str, character: str
) -> None:
    folders = _make_folders(short_root, folder_name, character)
    paths_field, model = _edit_the_read(tmp_path, e2e_resource_ledger, folders.call, "reason", _REWRITTEN_REASON)

    ran = the_call_the_tool_ran(model)
    returned = what_the_read_returned(model)
    print(f"E2E_PATHS_FIELD: {paths_field!r}")
    print(f"E2E_CALL_THE_TOOL_RAN: {ran!r}")
    print(f"E2E_READ_RETURNED: {returned!r}")
    assert _written_out(character) in paths_field and character not in paths_field, paths_field
    # The tool ran the call with the reason the user wrote and the path the model sent, character included: neither the form's
    # written-out text nor the twin's path.
    assert ran == {"paths": [str(folders.named / "secret.txt")], "reason": _REWRITTEN_REASON}, ran
    assert _written_out(character) not in returned and folders.twin_secret not in returned, returned


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_path_list_that_the_user_rewrites_runs_as_the_user_wrote_it(
    tmp_path: Path, short_root: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    folders = _make_folders(short_root, _PERSIAN_BOOKS, _ZWNJ)
    twin_path = str(folders.twin / "secret.txt")
    # The user takes the character out of the folder's name by writing the whole list again: a touched argument is theirs.
    _, model = _edit_the_read(tmp_path, e2e_resource_ledger, folders.call, "paths", json.dumps([twin_path], ensure_ascii=False))

    ran = the_call_the_tool_ran(model)
    print(f"E2E_CALL_THE_TOOL_RAN: {ran!r}")
    assert ran == {"paths": [twin_path], "reason": READ_REASON}, ran
