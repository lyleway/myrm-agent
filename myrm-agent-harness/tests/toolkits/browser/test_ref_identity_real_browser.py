"""Real-Chromium contract of ref identity: a ref names the element it was issued for, never another one.

Every test drives a local page loaded with `page.set_content` (no network), takes a snapshot the way the agent does
and acts through `BrowserSession.interact` with the refs it was given; `_ref_identity_page` logs which element
received each click. The contract is stated against the public session API only, so it holds for every ref mechanism.
What a snapshot shows and how its refs behave across scopes, depth limits and navigations is pinned in
`test_ref_snapshot_real_browser.py`. Run with:
`pytest -m integration tests/toolkits/browser/test_ref_identity_real_browser.py`.
"""

from __future__ import annotations

import contextlib

import pytest

from myrm_agent_harness.toolkits.browser.exceptions import RefNotFoundError
from myrm_agent_harness.toolkits.browser.session.view_update_payload import capture_browser_view_update_data
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._local_browser_session import local_session
from tests.toolkits.browser._ref_identity_page import (
    ICON,
    PASSWORD,
    ROWS_PAGE,
    approve_everything,
    clicks,
    open_page,
    ref_in_text,
    ref_of,
    refs_of,
    srcdoc,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_TODO_APP = """
<input id="all" type="checkbox"><label for="all">Mark all as complete</label>
<ul id="list"></ul>
<script>
const items=[{id:'a',t:'Buy milk',done:false},{id:'b',t:'Walk dog',done:false},{id:'c',t:'Write code',done:false}];
function render(){list.innerHTML=items.map(i=>`<li><input type="checkbox" ${i.done?'checked':''} onclick="toggle('${i.id}')">`
  +`<label>${i.t}</label><button onclick="destroy('${i.id}')"></button></li>`).join('');}
function toggle(id){const i=items.find(x=>x.id===id);i.done=!i.done;log({dataset:{id:'toggle-'+id}});render();}
function destroy(id){items.splice(items.findIndex(x=>x.id===id),1);log({dataset:{id:'destroy-'+id}});render();}
render();
</script>
"""


@pytest.fixture(autouse=True)
def approvals(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    return approve_everything(monkeypatch)


async def test_t1_nameless_icon_ref_hits_itself() -> None:
    """A ref issued for an unnamed icon button clicks that button, not the named one before it."""
    async with local_session() as session:
        buttons = "".join(f'<button data-id="i{n}" onclick="log(this)">{ICON}</button>' for n in (1, 2, 3))
        page = await open_page(session, f'<button data-id="save" onclick="log(this)">Save</button>{buttons}')
        nameless = refs_of(await session.snapshot(diff=False), "button", "")
        assert len(nameless) == 3
        for ref in nameless:
            await session.interact("click", ref)
        assert await clicks(page) == ["i1", "i2", "i3"]


async def test_t2_approval_gate_classifies_the_clicked_element(approvals: list[dict[str, str]]) -> None:
    """The element the approval gate judges is the element the click lands on."""
    async with local_session() as session:
        page = await open_page(
            session,
            '<button data-id="del" onclick="log(this)">Delete account</button>'
            f'<button data-id="i1" onclick="log(this)">{ICON}</button>'
            f'<button data-id="i2" onclick="log(this)">{ICON}</button>',
        )
        result = await session.snapshot(diff=False)
        await session.interact("click", refs_of(result, "button", "")[0])
        assert await clicks(page) == ["i1"]
        assert approvals == []
        await session.interact("click", ref_of(result, "button", "Delete account"))
        assert await clicks(page) == ["i1", "del"]
        assert approvals == [{"role": "button", "name": "Delete account"}]


async def test_t3_duplicate_name_ref_survives_or_fails_after_row_deletion() -> None:
    """With six identical 'Delete' buttons a ref follows its own row; a removed row's ref fails, not a neighbour."""
    async with local_session() as session:
        page = await open_page(session, ROWS_PAGE)
        deletes = refs_of(await session.snapshot(diff=False), "button", "Delete")
        assert len(deletes) == 6
        await page.evaluate("document.querySelector('[data-id=r1]').remove()")
        await session.interact("click", deletes[2])
        assert await clicks(page) == ["r3"]
        await page.evaluate("document.querySelector('[data-id=r5]').remove()")
        with pytest.raises(RefNotFoundError):
            await session.interact("click", deletes[4])
        assert await clicks(page) == ["r3"]


async def test_t4_second_table_writer_keeps_the_agents_numbering() -> None:
    """Refreshing the inspector view does not change what the refs the agent holds mean."""
    async with local_session() as session:
        page = await open_page(session, ROWS_PAGE)
        deletes = refs_of(await session.snapshot(diff=False), "button", "Delete")
        await capture_browser_view_update_data(session)
        await session.interact("click", deletes[0])
        assert await clicks(page) == ["r1"]
        await session.interact("click", deletes[3])
        assert await clicks(page) == ["r1", "r4"]


async def test_t5_batch_clicks_on_name_flipping_buttons() -> None:
    """Buttons that rename themselves when clicked are all reachable from one snapshot."""
    flip = "log(this);this.textContent='In cart'"
    async with local_session() as session:
        buttons = "".join(f'<button data-id="b{n}" onclick="{flip}">Add to cart</button>' for n in (1, 2, 3))
        page = await open_page(session, buttons)
        refs = refs_of(await session.snapshot(diff=False), "button", "Add to cart")
        assert len(refs) == 3
        for ref in refs:
            await session.interact("click", ref)
        assert await clicks(page) == ["b1", "b2", "b3"]


async def test_t6_rerendering_list_never_redirects_a_click() -> None:
    """On a list the app rebuilds after every click, a ref hits its own item or fails, never another item."""
    async with local_session() as session:
        page = await open_page(session, _TODO_APP)
        toggles = refs_of(await session.snapshot(diff=False), "checkbox", "")
        assert len(toggles) == 3
        await session.interact("click", toggles[1])
        assert await clicks(page) == ["toggle-b"]
        with contextlib.suppress(RefNotFoundError):
            await session.interact("click", toggles[2])
        assert await clicks(page) in (["toggle-b"], ["toggle-b", "toggle-c"])


async def test_t7_iframe_ref_in_the_text_is_the_ref_that_clicks_inside_the_iframe() -> None:
    """The ref printed next to an iframe control, used as printed, lands inside that iframe."""
    inner = "<button onclick=\"parent.document.body.dataset.clicks+='inner,'\">Inner</button>"
    async with local_session() as session:
        page = await open_page(
            session, f'<button data-id="main" onclick="log(this)">Main</button><iframe {srcdoc(inner)}></iframe>'
        )
        result = await session.snapshot(diff=False)
        ref = ref_in_text(result.aria_tree, 'button "Inner"')
        assert ref in result.refs
        await session.interact("click", ref)
        assert await clicks(page) == ["inner"]


async def test_t8_iframe_removal_does_not_shift_the_refs_of_later_iframes() -> None:
    """After the first of two iframes goes away, the second one's refs keep pointing into the second."""

    def frame(frame_id: str) -> str:
        inner = f"<button onclick=\"parent.document.body.dataset.clicks+='{frame_id},'\">Go {frame_id}</button>"
        return f'<iframe id="f{frame_id}" {srcdoc(inner)}></iframe>'

    async with local_session() as session:
        page = await open_page(session, frame("A") + frame("B"))
        old_b = ref_of(await session.snapshot(diff=False), "button", "Go B")
        await page.evaluate("document.getElementById('fA').remove()")
        await session.interact("click", old_b)
        assert await clicks(page) == ["B"]
        after = await session.snapshot(diff=False)
        assert "Go A" not in after.aria_tree
        await session.interact("click", ref_of(after, "button", "Go B"))
        assert await clicks(page) == ["B", "B"]


async def test_t9_password_value_is_absent_from_text_and_table() -> None:
    """A password field's value never reaches the model through the snapshot text or the ref table."""
    async with local_session() as session:
        await open_page(session, f'<input type="password" aria-label="Pw" value="{PASSWORD}"><button>Go</button>')
        result = await session.snapshot(scope="full", diff=False)
        assert PASSWORD not in result.aria_tree
        assert all(PASSWORD not in f"{info.role}{info.name}" for info in result.refs.values())
        assert 'textbox "Pw"' in result.aria_tree


async def test_t9b_password_value_is_absent_inside_an_iframe() -> None:
    """The redaction reaches a password field that lives in an iframe."""
    framed = f'<input type="password" aria-label="Framed" value="{PASSWORD}">'
    async with local_session() as session:
        await open_page(session, f"<iframe {srcdoc(framed)}></iframe>")
        result = await session.snapshot(scope="full", diff=False)
        assert 'textbox "Framed"' in result.aria_tree
        assert PASSWORD not in result.aria_tree


async def test_t9c_password_value_is_absent_inside_an_open_shadow_root() -> None:
    """The redaction reaches a password field that lives in an open shadow root."""
    shadow = (
        "<div id=host></div><script>host.attachShadow({mode:'open'}).innerHTML="
        f"'<input type=password aria-label=Shadowed value={PASSWORD}>';</script>"
    )
    async with local_session() as session:
        await open_page(session, shadow)
        result = await session.snapshot(scope="full", diff=False)
        assert 'textbox "Shadowed"' in result.aria_tree
        assert PASSWORD not in result.aria_tree


async def test_t9d_a_text_box_that_shows_the_password_is_masked_with_it() -> None:
    """The same string in another element, such as the revealed copy of a password field, is masked too."""
    revealed = f'<input type="text" aria-label="Revealed" value="{PASSWORD}">'
    async with local_session() as session:
        await open_page(session, f'<input type="password" aria-label="Pw" value="{PASSWORD}">{revealed}')
        result = await session.snapshot(scope="full", diff=False)
        assert 'textbox "Revealed"' in result.aria_tree
        assert PASSWORD not in result.aria_tree
