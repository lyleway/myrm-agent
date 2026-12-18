"""Live-stack API E2E: a live model meets a cookie dialog, and the browser leaves the dialog to the model.

Task flow: a custom agent with the browser toolkit mounted is asked to open a local article page, decline the cookies with
the dialog's own button and read the headline back. The page reports every load, every dialog button pressed and every
element something other than the dialog's own handler took out of it, and the test trusts that record instead of the
model's account: the dialog was on the page at each load, the only choice the page saw is the "Reject all" the model
pressed (nothing pressed "Accept all" on the way in, nothing removed the dialog or the page's own cookie settings form),
and the navigation result does not tell the model a consent was handled for it.

The page also has a name field and a password field above the dialog. Every picture of the page the inspector gets, in
the stream and in the answer to its refresh, shows the password field as the mask colour and the name field as it is.

Run::

    ./myrm-dev test -m e2e myrm-agent/myrm-agent-server/tests/api/agent/test_browser_consent_live_api_e2e.py
"""

from __future__ import annotations

import io
import re
from typing import cast

import pytest
from PIL import Image

from tests.api.agent.browser_live_helpers import LiveTurn, published_views, run_live_turn, screenshot_of
from tests.api.agent.skill_manage_api_helpers import requires_live_model
from tests.support.browser_consent_lab import HEADLINE, NAME_FIELD, PASSWORD_FIELD, ConsentLab

CONSENT_HANDLED_NOTICE = re.compile(r"consent auto-accepted", re.IGNORECASE)
MASK_COLOUR = (255, 0, 255)
# A JPEG smears the solid mask colour by a few levels at the edges of the box.
JPEG_TOLERANCE = 48
MASKED_SHARE = 0.6
BARE_SHARE = 0.02


def _task_prompt(page_url: str) -> str:
    return (
        f"Use the browser tools on the local page {page_url} . The page shows a cookie dialog. "
        "Decline the cookies: press the dialog's 'Reject all' button, and never accept. "
        "Then reply with exactly one line: HEADLINE=<the headline of the page>"
    )


def _mask_share(region: Image.Image) -> float:
    """The share of *region* painted in the mask colour."""
    painted = sum(
        count
        for count, colour in region.getcolors(maxcolors=region.width * region.height) or []
        if isinstance(colour, tuple)
        and all(abs(level - mask) <= JPEG_TOLERANCE for level, mask in zip(colour, MASK_COLOUR, strict=True))
    )
    return painted / (region.width * region.height)


def _box_of(pictures: list[dict[str, object]], field: str) -> dict[str, int] | None:
    """Where the field is, as the first picture that lists it says: the page does not move between the pictures."""
    for view in pictures:
        refs = cast("dict[str, dict[str, object]]", view["refs"])
        for info in refs.values():
            if info.get("name") == field and info.get("bbox"):
                return cast("dict[str, int]", info["bbox"])
    return None


def _share_at(view: dict[str, object], box: dict[str, int]) -> float:
    """The share of the box that is mask colour in the view's picture."""
    image = Image.open(io.BytesIO(screenshot_of(view))).convert("RGB")
    scale = image.width / box["viewport_width"]
    left, top = round(box["viewport_x"] * scale), round(box["viewport_y"] * scale)
    return _mask_share(image.crop((left, top, left + round(box["width"] * scale), top + round(box["height"] * scale))))


def _pictures_of(run: LiveTurn) -> list[dict[str, object]]:
    """Every inspector picture of the turn: the views its streams published, then the answer to the refresh."""
    pictures = published_views(run.events)
    if run.refresh is not None and run.refresh.status == 200:
        pictures.append(run.refresh.body)
    return pictures


def _assert_navigation_claims_no_consent(run: LiveTurn) -> None:
    navigations = run.tool_results.get("browser_navigate_tool", [])
    assert navigations, f"the model never navigated; tools: {sorted(run.tool_results)}"
    claimed = [result for result in navigations if CONSENT_HANDLED_NOTICE.search(result)]
    assert not claimed, f"the navigation told the model a consent was handled for it: {claimed[0][:400]}"


def _assert_headline(answer: str) -> None:
    """The model's last ``HEADLINE=`` is its report; the chat text before it may quote the template of the task."""
    reported = re.findall(r"HEADLINE\s*=\s*([^\n]+)", answer)
    assert reported, f"the final line has no HEADLINE=: {answer[-400:]}"
    assert reported[-1].strip(" .\"'`") == HEADLINE, answer[-400:]


def _assert_every_picture_hides_the_password_and_shows_the_name(run: LiveTurn) -> None:
    pictures = _pictures_of(run)
    password_box, name_box = _box_of(pictures, PASSWORD_FIELD), _box_of(pictures, NAME_FIELD)
    assert password_box and name_box, (
        f"none of the {len(pictures)} pictures lists the {PASSWORD_FIELD!r} and {NAME_FIELD!r} fields"
    )
    password = [_share_at(view, password_box) for view in pictures]
    name = [_share_at(view, name_box) for view in pictures]
    print(f"E2E_PICTURES: n={len(pictures)} password={password} name={name} chat_id={run.chat_id}", flush=True)
    assert all(share > MASKED_SHARE for share in password), f"a picture shows the password field: {password}"
    assert all(share < BARE_SHARE for share in name), f"a picture masks the name field: {name}"


@pytest.mark.e2e
@pytest.mark.timeout(560)
@requires_live_model
def test_live_model_declines_the_cookie_dialog_itself_and_every_picture_hides_the_password() -> None:
    with ConsentLab() as lab:
        run = run_live_turn(_task_prompt(lab.url))
        loads, choices, removed = lab.loads_with_dialog(), lab.consent_choices(), lab.removed_nodes()
    print(f"E2E_PAGE_RECORD: loads={loads} consents={choices} removed={removed} chat_id={run.chat_id}", flush=True)

    assert loads and all(loads), f"the page was not loaded with its dialog: {loads}"
    assert choices and set(choices) == {"reject"}, f"the dialog saw {choices}, wanted only the model's 'reject'"
    assert len(choices) <= len(loads), f"the dialog was pressed {len(choices)} times for {len(loads)} loads"
    assert not removed, f"something other than the dialog's own handler took {removed} out of the page"
    assert run.refresh is not None and run.refresh.status == 200, f"the inspector's refresh was not answered: {run.refresh}"
    _assert_navigation_claims_no_consent(run)
    _assert_headline(run.answer)
    _assert_every_picture_hides_the_password_and_shows_the_name(run)
