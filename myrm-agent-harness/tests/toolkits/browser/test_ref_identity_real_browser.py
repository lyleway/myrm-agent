"""Real-Chromium contract of ref identity: a ref names the element it was issued for, never another one.

Every test drives a local page loaded with `page.set_content` (no network), takes a snapshot the way the agent does
and acts through `BrowserSession.interact` with the refs it was given. The page logs which element received the click
into a `data-clicks` attribute (the DOM is the one thing the page's scripts and Patchright's isolated evaluation
world share), so a wrong target is a failed assertion and not a guess. The contract is stated against the public
session API only, so it holds for every ref mechanism. Run with:
`pytest -m integration tests/toolkits/browser/test_ref_identity_real_browser.py`.
"""

from __future__ import annotations

import contextlib
import html
import re
import time
from collections.abc import Mapping
from urllib.parse import quote

import pytest
from patchright.async_api import Page

from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.exceptions import RefNotFoundError
from myrm_agent_harness.toolkits.browser.session.snapshot_result import SnapshotResult
from myrm_agent_harness.toolkits.browser.session.view_update_payload import capture_browser_view_update_data
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo, parse_ref
from myrm_agent_harness.toolkits.browser.tools import semantic_dom_hitl
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._local_browser_session import local_session

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_LOG = "<script>const log=(el)=>{document.body.dataset.clicks+=el.dataset.id+','};</script>"
_ICON = '<svg width="8" height="8"><rect width="8" height="8"/></svg>'
_ROWS = "".join(
    f'<tr data-id="r{n}"><td>INV-100{n}</td><td><button onclick="del(this)">Delete</button></td></tr>'
    for n in range(1, 7)
)
_ROWS_PAGE = (
    "<h1>Pending invoices</h1><table><tbody>"
    + _ROWS
    + "</tbody></table><script>function del(b){const tr=b.closest('tr');log(tr);tr.remove();}</script>"
)
_PASSWORD = "s3cretPW"


@pytest.fixture(autouse=True)
def approvals(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """The approval gate answers yes to everything and lists the elements it was asked about."""
    asked: list[dict[str, str]] = []

    async def record_and_approve(**kwargs: object) -> None:
        element = kwargs["element"]
        assert isinstance(element, dict)
        asked.append({"role": element["role"], "name": element["name"]})

    monkeypatch.setattr(semantic_dom_hitl, "_require_hitl_approval", record_and_approve)
    return asked


async def _open(session: BrowserSession, body: str) -> Page:
    page = session.get_active_page()
    await page.set_content(f'<!DOCTYPE html><html><body data-clicks="">{_LOG}{body}</body></html>')
    return page


async def _clicks(page: Page) -> list[str]:
    return [click for click in (await page.evaluate("document.body.dataset.clicks")).split(",") if click]


def _srcdoc(inner_html: str) -> str:
    return f'srcdoc="{html.escape(inner_html)}"'


def _refs(result: SnapshotResult, role: str, name: str | None = None) -> list[str]:
    """The refs of a snapshot for one role (and name), in document order."""
    return [ref for ref, info in result.refs.items() if info.role == role and (name is None or info.name == name)]


def _ref(result: SnapshotResult, role: str, name: str) -> str:
    refs = _refs(result, role, name)
    assert refs, f"no {role} {name!r} in the ref table: {dict(result.refs)}"
    return refs[0]


def _ref_in_text(tree: str, fragment: str) -> str:
    """The ref a model reads off the rendered line that holds `fragment`."""
    line = next(line for line in tree.splitlines() if fragment in line)
    found = re.search(r"\[ref=([^\]]+)\]", line)
    assert found is not None, f"no ref on line: {line!r}"
    return found.group(1)


def _by_identity(refs: Mapping[str, RefInfo]) -> dict[tuple[str, str, int], str]:
    """Ref per (role, name, occurrence): what a ref means, independent of its spelling."""
    seen: dict[tuple[str, str], int] = {}
    identity: dict[tuple[str, str, int], str] = {}
    for ref, info in refs.items():
        key = (info.role, info.name)
        identity[(*key, seen.get(key, 0))] = ref
        seen[key] = seen.get(key, 0) + 1
    return identity


async def test_t1_nameless_icon_ref_hits_itself() -> None:
    """E15: a ref issued for an unnamed icon button clicks that button, not the named one before it."""
    async with local_session() as session:
        buttons = "".join(f'<button data-id="i{n}" onclick="log(this)">{_ICON}</button>' for n in (1, 2, 3))
        page = await _open(session, f'<button data-id="save" onclick="log(this)">Save</button>{buttons}')
        nameless = _refs(await session.snapshot(diff=False), "button", "")
        assert len(nameless) == 3
        for ref in nameless:
            await session.interact("click", ref)
        assert await _clicks(page) == ["i1", "i2", "i3"]


async def test_t2_approval_gate_classifies_the_clicked_element(approvals: list[dict[str, str]]) -> None:
    """E16: the element the approval gate judges is the element the click lands on."""
    async with local_session() as session:
        page = await _open(
            session,
            '<button data-id="del" onclick="log(this)">Delete account</button>'
            f'<button data-id="i1" onclick="log(this)">{_ICON}</button>'
            f'<button data-id="i2" onclick="log(this)">{_ICON}</button>',
        )
        result = await session.snapshot(diff=False)
        await session.interact("click", _refs(result, "button", "")[0])
        assert await _clicks(page) == ["i1"]
        assert approvals == []
        await session.interact("click", _ref(result, "button", "Delete account"))
        assert await _clicks(page) == ["i1", "del"]
        assert approvals == [{"role": "button", "name": "Delete account"}]


async def test_t3_duplicate_name_ref_survives_or_fails_after_row_deletion() -> None:
    """E21: with six identical 'Delete' buttons a ref follows its own row; a removed row's ref fails, not a neighbour."""
    async with local_session() as session:
        page = await _open(session, _ROWS_PAGE)
        deletes = _refs(await session.snapshot(diff=False), "button", "Delete")
        assert len(deletes) == 6
        await page.evaluate("document.querySelector('[data-id=r1]').remove()")
        await session.interact("click", deletes[2])
        assert await _clicks(page) == ["r3"]
        await page.evaluate("document.querySelector('[data-id=r5]').remove()")
        with pytest.raises(RefNotFoundError):
            await session.interact("click", deletes[4])
        assert await _clicks(page) == ["r3"]


async def test_t4_second_table_writer_keeps_the_agents_numbering() -> None:
    """E20: refreshing the inspector view does not change what the refs the agent holds mean."""
    async with local_session() as session:
        page = await _open(session, _ROWS_PAGE)
        deletes = _refs(await session.snapshot(diff=False), "button", "Delete")
        await capture_browser_view_update_data(session)
        await session.interact("click", deletes[0])
        assert await _clicks(page) == ["r1"]
        await session.interact("click", deletes[3])
        assert await _clicks(page) == ["r1", "r4"]


async def test_t5_batch_clicks_on_name_flipping_buttons() -> None:
    """E19: buttons that rename themselves when clicked are all reachable from one snapshot."""
    flip = "log(this);this.textContent='In cart'"
    async with local_session() as session:
        buttons = "".join(f'<button data-id="b{n}" onclick="{flip}">Add to cart</button>' for n in (1, 2, 3))
        page = await _open(session, buttons)
        refs = _refs(await session.snapshot(diff=False), "button", "Add to cart")
        assert len(refs) == 3
        for ref in refs:
            await session.interact("click", ref)
        assert await _clicks(page) == ["b1", "b2", "b3"]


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


async def test_t6_rerendering_list_never_redirects_a_click() -> None:
    """E18: on a list the app rebuilds after every click, a ref hits its own item or fails, never another item."""
    async with local_session() as session:
        page = await _open(session, _TODO_APP)
        toggles = _refs(await session.snapshot(diff=False), "checkbox", "")
        assert len(toggles) == 3
        await session.interact("click", toggles[1])
        assert await _clicks(page) == ["toggle-b"]
        with contextlib.suppress(RefNotFoundError):
            await session.interact("click", toggles[2])
        assert await _clicks(page) in (["toggle-b"], ["toggle-b", "toggle-c"])


async def test_t7_iframe_ref_in_the_text_is_the_ref_that_clicks_inside_the_iframe() -> None:
    """E1/E2: the ref printed next to an iframe control, used as printed, lands inside that iframe."""
    inner = "<button onclick=\"parent.document.body.dataset.clicks+='inner,'\">Inner</button>"
    async with local_session() as session:
        page = await _open(
            session, f'<button data-id="main" onclick="log(this)">Main</button><iframe {_srcdoc(inner)}></iframe>'
        )
        result = await session.snapshot(diff=False)
        ref = _ref_in_text(result.aria_tree, 'button "Inner"')
        assert ref in result.refs
        await session.interact("click", ref)
        assert await _clicks(page) == ["inner"]


async def test_t8_iframe_removal_does_not_shift_the_refs_of_later_iframes() -> None:
    """E3: after the first of two iframes goes away, the second one's refs keep pointing into the second."""

    def frame(frame_id: str) -> str:
        inner = f"<button onclick=\"parent.document.body.dataset.clicks+='{frame_id},'\">Go {frame_id}</button>"
        return f'<iframe id="f{frame_id}" {_srcdoc(inner)}></iframe>'

    async with local_session() as session:
        page = await _open(session, frame("A") + frame("B"))
        old_b = _ref(await session.snapshot(diff=False), "button", "Go B")
        await page.evaluate("document.getElementById('fA').remove()")
        await session.interact("click", old_b)
        assert await _clicks(page) == ["B"]
        after = await session.snapshot(diff=False)
        assert "Go A" not in after.aria_tree
        await session.interact("click", _ref(after, "button", "Go B"))
        assert await _clicks(page) == ["B", "B"]


async def test_t9_password_value_is_absent_from_text_and_table() -> None:
    """E28: a password field's value never reaches the model through the snapshot text or the ref table."""
    async with local_session() as session:
        await _open(session, f'<input type="password" aria-label="Pw" value="{_PASSWORD}"><button>Go</button>')
        result = await session.snapshot(scope="full", diff=False)
        assert _PASSWORD not in result.aria_tree
        assert all(_PASSWORD not in f"{info.role}{info.name}" for info in result.refs.values())
        assert 'textbox "Pw"' in result.aria_tree


async def test_t9b_password_value_is_absent_inside_an_iframe() -> None:
    """E64: the redaction reaches a password field that lives in an iframe."""
    framed = f'<input type="password" aria-label="Framed" value="{_PASSWORD}">'
    async with local_session() as session:
        await _open(session, f"<iframe {_srcdoc(framed)}></iframe>")
        result = await session.snapshot(scope="full", diff=False)
        assert 'textbox "Framed"' in result.aria_tree
        assert _PASSWORD not in result.aria_tree


async def test_t9c_password_value_is_absent_inside_an_open_shadow_root() -> None:
    """E64: the redaction reaches a password field that lives in an open shadow root."""
    shadow = (
        "<div id=host></div><script>host.attachShadow({mode:'open'}).innerHTML="
        f"'<input type=password aria-label=Shadowed value={_PASSWORD}>';</script>"
    )
    async with local_session() as session:
        await _open(session, shadow)
        result = await session.snapshot(scope="full", diff=False)
        assert 'textbox "Shadowed"' in result.aria_tree
        assert _PASSWORD not in result.aria_tree


async def test_t9d_a_text_box_that_shows_the_password_is_masked_with_it() -> None:
    """E93: the same string in another element, such as the revealed copy of a password field, is masked too."""
    revealed = f'<input type="text" aria-label="Revealed" value="{_PASSWORD}">'
    async with local_session() as session:
        await _open(session, f'<input type="password" aria-label="Pw" value="{_PASSWORD}">{revealed}')
        result = await session.snapshot(scope="full", diff=False)
        assert 'textbox "Revealed"' in result.aria_tree
        assert _PASSWORD not in result.aria_tree


_YAML_SENSITIVE_WORDS = (
    "=",
    "<<",
    "~",
    "2024-01-01",
    "12:30:45",
    "yes",
    "no",
    "on",
    "off",
    "null",
    "1e3",
    "0x1F",
    ".inf",
    "1_000",
    "true",
    "y",
    "n",
)


async def test_t10_text_that_yaml_one_one_misreads_is_snapshotted_verbatim() -> None:
    """E6: words YAML 1.1 turns into booleans, numbers, dates or merge keys appear in the text exactly as written."""
    async with local_session() as session:
        await _open(session, "".join(f"<p>{html.escape(word)}</p>" for word in _YAML_SENSITIVE_WORDS))
        tree = (await session.snapshot(scope="full", diff=False)).aria_tree
        tokens = {token for line in tree.splitlines() for token in line.replace('"', "").split()}
        assert not [word for word in _YAML_SENSITIVE_WORDS if word not in tokens]


async def test_t11_open_shadow_dom_button_is_clickable() -> None:
    """E22 S7: a button inside an open shadow root gets a ref that clicks it."""
    script = (
        "<div id=host></div><script>const b=document.createElement('button');b.textContent='Shadow Btn';"
        "b.dataset.id='shadow';b.onclick=()=>log(b);host.attachShadow({mode:'open'}).append(b);</script>"
    )
    async with local_session() as session:
        page = await _open(session, script)
        await session.interact("click", _ref(await session.snapshot(diff=False), "button", "Shadow Btn"))
        assert await _clicks(page) == ["shadow"]


async def test_t12_select_option_through_a_dropdown_ref() -> None:
    """E22 S5, E65: the `select` action works through the ref of a native dropdown."""
    dropdown = '<select aria-label="Fruit"><option value="a">Apple</option><option value="b">Banana</option></select>'
    async with local_session() as session:
        page = await _open(session, dropdown)
        await session.interact("select", _ref(await session.snapshot(diff=False), "combobox", "Fruit"), "b")
        assert await page.evaluate("document.querySelector('select').value") == "b"


async def test_t13_scoped_snapshot_issues_the_same_refs_as_the_full_page() -> None:
    """E22 S11, E66: a scoped snapshot shows only its region, and a ref means the same element in it and in a full page."""
    nav = "".join(f'<button data-id="{name.lower()}" onclick="log(this)">{name}</button>' for name in ("One", "Two"))
    panel = "".join(
        f'<button data-id="{name.lower()}" onclick="log(this)">{name}</button>' for name in ("Three", "Four")
    )
    async with local_session() as session:
        page = await _open(session, f'<nav>{nav}</nav><div id="panel">{panel}</div>')
        scoped = await session.snapshot(selector="#panel", diff=False)
        assert 'button "One"' not in scoped.aria_tree
        full = await session.snapshot(diff=False)
        assert {("button", name) for name in ("One", "Two", "Three", "Four")} <= {
            (info.role, info.name) for info in full.refs.values()
        }
        full_identity = _by_identity(full.refs)
        for key, ref in _by_identity(scoped.refs).items():
            assert full_identity[key] == ref
        await session.interact("click", _ref(scoped, "button", "Four"))
        assert await _clicks(page) == ["four"]


async def test_t14_old_ref_fails_loudly_after_navigation() -> None:
    """E22 S8: after the page navigates away, a ref from the old page raises at once and clicks nothing."""
    async with local_session() as session:
        page = await _open(session, '<button data-id="old" onclick="log(this)">Old</button>')
        old = _ref(await session.snapshot(diff=False), "button", "Old")
        new_page = "<body data-clicks=''><button onclick=\"document.body.dataset.clicks+='new,'\">New</button></body>"
        await page.goto(f"data:text/html,{quote(new_page)}")
        started = time.monotonic()
        with pytest.raises(RefNotFoundError):
            await session.interact("click", old)
        assert time.monotonic() - started < 5
        assert await _clicks(page) == []


# Names that make the browser write the whole key single-quoted: ": ", a quote, a leading colon or " #".
_QUOTED_KEY_NAMES = ("Q: A", 'Fiske\'s "Guide": volume 2', "Part 1 - Overview # intro", ": leading colon")


async def test_t15_names_that_make_the_browser_quote_the_whole_line_keep_their_refs() -> None:
    """E69: an element whose name forces single-quoting is still in the ref table under its name and clicks itself."""
    buttons = "".join(
        f'<button data-id="b{index}" onclick="log(this)">{html.escape(name)}</button>'
        for index, name in enumerate(_QUOTED_KEY_NAMES)
    )
    async with local_session() as session:
        page = await _open(session, buttons)
        result = await session.snapshot(diff=False)
        for name in _QUOTED_KEY_NAMES:
            await session.interact("click", _ref(result, "button", name))
        assert await _clicks(page) == [f"b{index}" for index in range(len(_QUOTED_KEY_NAMES))]


async def test_t16_max_depth_keeps_the_levels_below_the_root_and_the_refs_it_shows_still_click() -> None:
    """E69: `max_depth=N` shows N levels below the document, and a ref shown at that depth is the ref of the full page."""
    body = (
        '<main><button data-id="top" onclick="log(this)">Top</button>'
        '<ul><li><button data-id="deep" onclick="log(this)">Deep</button></li></ul></main>'
    )
    async with local_session() as session:
        page = await _open(session, body)
        shallow = await session.snapshot(diff=False, max_depth=2)
        full = await session.snapshot(diff=False)
        assert [role for role in ("main", "list", "listitem") if f"- {role}" in shallow.aria_tree] == ["main", "list"]
        assert 'button "Deep"' not in shallow.aria_tree
        assert _ref(shallow, "button", "Top") == _ref(full, "button", "Top")
        await session.interact("click", _ref(shallow, "button", "Top"))
        assert await _clicks(page) == ["top"]


@pytest.mark.parametrize("earlier_pages", [0, 2], ids=["first page of the tab", "third page of the tab"])
async def test_t17_a_snapshot_of_part_of_the_page_taken_in_between_leaves_the_earlier_refs_usable(
    earlier_pages: int,
) -> None:
    """E22 S11, E77: refs accumulate per document, so a region or a depth limit in between does not invalidate a batch.

    The browser resolves a ref against its latest snapshot only, and a region snapshot covers just that region: the
    refs outside it are brought back by one whole-page capture, while an element the page removed meanwhile still fails.
    From its second page on a tab's top frame numbers its refs with a frame prefix, which must not change any of this.
    """
    body = (
        '<nav><button data-id="one" onclick="log(this)">One</button>'
        '<button data-id="gone" onclick="log(this)">Gone</button></nav>'
        '<div id="panel"><ul><li><button data-id="two" onclick="log(this)">Two</button></li></ul></div>'
    )
    async with local_session() as session:
        for index in range(earlier_pages):
            await session.get_active_page().goto(f"data:text/html,<p>page {index}</p>")
        page = await _open(session, body)
        full = await session.snapshot(diff=False)
        one, gone = _ref(full, "button", "One"), _ref(full, "button", "Gone")
        await session.snapshot(diff=False, selector="#panel")
        await session.interact("click", one)
        await session.snapshot(diff=False, max_depth=1)
        await session.interact("click", one)
        await session.snapshot(diff=False, selector="#panel")
        await page.evaluate("document.querySelector('[data-id=gone]').remove()")
        with pytest.raises(RefNotFoundError):
            await session.interact("click", gone)
        assert await _clicks(page) == ["one", "one"]


async def test_t18_the_top_frame_numbers_its_refs_with_a_prefix_of_its_own_from_the_second_page_of_a_tab_on() -> None:
    """E77: the ref grammar `parse_ref` reads.

    The first page of a tab has plain refs; every later page numbers its top frame anew, and an iframe always has a
    number different from the top frame's.
    """
    page_html = '<button>Top</button><iframe srcdoc="<button>Inner</button>"></iframe>'
    async with local_session() as session:
        page = session.get_active_page()
        frames: list[tuple[int, int]] = []
        for _ in range(3):
            await page.goto(f"data:text/html,{quote(page_html)}")
            result = await session.snapshot(diff=False)
            top, inner = parse_ref(_ref(result, "button", "Top")), parse_ref(_ref(result, "button", "Inner"))
            assert top is not None
            assert inner is not None
            frames.append((top[0], inner[0]))
        tops = [top for top, _ in frames]
        assert tops[0] == 0
        assert len(set(tops)) == 3
        assert all(inner != top for top, inner in frames)
