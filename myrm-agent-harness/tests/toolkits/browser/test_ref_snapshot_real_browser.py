"""Real-Chromium contract of the snapshot text and the ref table: the text shows the page as written, and the refs
it issues keep acting on their own elements across scopes, depth limits and navigations.

Same harness as `test_ref_identity_real_browser.py`: local pages, the public session API and the click log of
`_ref_identity_page`. Run with: `pytest -m integration tests/toolkits/browser/test_ref_snapshot_real_browser.py`.
"""

from __future__ import annotations

import html
import time
from urllib.parse import quote

import pytest

from myrm_agent_harness.toolkits.browser.exceptions import RefNotFoundError
from myrm_agent_harness.toolkits.browser.snapshot import parse_ref
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._local_browser_session import local_session
from tests.toolkits.browser._ref_identity_page import (
    approve_everything,
    by_identity,
    clicks,
    open_page,
    ref_of,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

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
# Names that make the browser write the whole key single-quoted: ": ", a quote, a leading colon or " #".
_QUOTED_KEY_NAMES = ("Q: A", 'Fiske\'s "Guide": volume 2', "Part 1 - Overview # intro", ": leading colon")


@pytest.fixture(autouse=True)
def _approving_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    approve_everything(monkeypatch)


async def test_t10_text_that_yaml_one_one_misreads_is_snapshotted_verbatim() -> None:
    """Words YAML 1.1 turns into booleans, numbers, dates or merge keys appear in the text exactly as written."""
    async with local_session() as session:
        await open_page(session, "".join(f"<p>{html.escape(word)}</p>" for word in _YAML_SENSITIVE_WORDS))
        tree = (await session.snapshot(scope="full", diff=False)).aria_tree
        tokens = {token for line in tree.splitlines() for token in line.replace('"', "").split()}
        assert not [word for word in _YAML_SENSITIVE_WORDS if word not in tokens]


async def test_t11_open_shadow_dom_button_is_clickable() -> None:
    """A button inside an open shadow root gets a ref that clicks it."""
    script = (
        "<div id=host></div><script>const b=document.createElement('button');b.textContent='Shadow Btn';"
        "b.dataset.id='shadow';b.onclick=()=>log(b);host.attachShadow({mode:'open'}).append(b);</script>"
    )
    async with local_session() as session:
        page = await open_page(session, script)
        await session.interact("click", ref_of(await session.snapshot(diff=False), "button", "Shadow Btn"))
        assert await clicks(page) == ["shadow"]


async def test_t12_select_option_through_a_dropdown_ref() -> None:
    """The `select` action works through the ref of a native dropdown."""
    dropdown = '<select aria-label="Fruit"><option value="a">Apple</option><option value="b">Banana</option></select>'
    async with local_session() as session:
        page = await open_page(session, dropdown)
        await session.interact("select", ref_of(await session.snapshot(diff=False), "combobox", "Fruit"), "b")
        assert await page.evaluate("document.querySelector('select').value") == "b"


async def test_t13_scoped_snapshot_issues_the_same_refs_as_the_full_page() -> None:
    """A scoped snapshot shows only its region, and a ref means the same element in it and in a full page."""
    nav = "".join(f'<button data-id="{name.lower()}" onclick="log(this)">{name}</button>' for name in ("One", "Two"))
    panel = "".join(
        f'<button data-id="{name.lower()}" onclick="log(this)">{name}</button>' for name in ("Three", "Four")
    )
    async with local_session() as session:
        page = await open_page(session, f'<nav>{nav}</nav><div id="panel">{panel}</div>')
        scoped = await session.snapshot(selector="#panel", diff=False)
        assert 'button "One"' not in scoped.aria_tree
        full = await session.snapshot(diff=False)
        assert {("button", name) for name in ("One", "Two", "Three", "Four")} <= {
            (info.role, info.name) for info in full.refs.values()
        }
        full_identity = by_identity(full.refs)
        for key, ref in by_identity(scoped.refs).items():
            assert full_identity[key] == ref
        await session.interact("click", ref_of(scoped, "button", "Four"))
        assert await clicks(page) == ["four"]


async def test_t14_old_ref_fails_loudly_after_navigation() -> None:
    """After the page navigates away, a ref from the old page raises at once and clicks nothing."""
    async with local_session() as session:
        page = await open_page(session, '<button data-id="old" onclick="log(this)">Old</button>')
        old = ref_of(await session.snapshot(diff=False), "button", "Old")
        new_page = "<body data-clicks=''><button onclick=\"document.body.dataset.clicks+='new,'\">New</button></body>"
        await page.goto(f"data:text/html,{quote(new_page)}")
        started = time.monotonic()
        with pytest.raises(RefNotFoundError):
            await session.interact("click", old)
        assert time.monotonic() - started < 5
        assert await clicks(page) == []


async def test_t15_names_that_make_the_browser_quote_the_whole_line_keep_their_refs() -> None:
    """An element whose name forces single-quoting is still in the ref table under its name and clicks itself."""
    buttons = "".join(
        f'<button data-id="b{index}" onclick="log(this)">{html.escape(name)}</button>'
        for index, name in enumerate(_QUOTED_KEY_NAMES)
    )
    async with local_session() as session:
        page = await open_page(session, buttons)
        result = await session.snapshot(diff=False)
        for name in _QUOTED_KEY_NAMES:
            await session.interact("click", ref_of(result, "button", name))
        assert await clicks(page) == [f"b{index}" for index in range(len(_QUOTED_KEY_NAMES))]


async def test_t16_max_depth_keeps_the_levels_below_the_root_and_the_refs_it_shows_still_click() -> None:
    """`max_depth=N` shows N levels below the document, and a ref shown at that depth is the ref of the full page."""
    body = (
        '<main><button data-id="top" onclick="log(this)">Top</button>'
        '<ul><li><button data-id="deep" onclick="log(this)">Deep</button></li></ul></main>'
    )
    async with local_session() as session:
        page = await open_page(session, body)
        shallow = await session.snapshot(diff=False, max_depth=2)
        full = await session.snapshot(diff=False)
        assert [role for role in ("main", "list", "listitem") if f"- {role}" in shallow.aria_tree] == ["main", "list"]
        assert 'button "Deep"' not in shallow.aria_tree
        assert ref_of(shallow, "button", "Top") == ref_of(full, "button", "Top")
        await session.interact("click", ref_of(shallow, "button", "Top"))
        assert await clicks(page) == ["top"]


@pytest.mark.parametrize("earlier_pages", [0, 2], ids=["first page of the tab", "third page of the tab"])
async def test_t17_a_snapshot_of_part_of_the_page_taken_in_between_leaves_the_earlier_refs_usable(
    earlier_pages: int,
) -> None:
    """Refs accumulate per document, so a region or a depth limit in between does not invalidate a batch.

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
        page = await open_page(session, body)
        full = await session.snapshot(diff=False)
        one, gone = ref_of(full, "button", "One"), ref_of(full, "button", "Gone")
        await session.snapshot(diff=False, selector="#panel")
        await session.interact("click", one)
        await session.snapshot(diff=False, max_depth=1)
        await session.interact("click", one)
        await session.snapshot(diff=False, selector="#panel")
        await page.evaluate("document.querySelector('[data-id=gone]').remove()")
        with pytest.raises(RefNotFoundError):
            await session.interact("click", gone)
        assert await clicks(page) == ["one", "one"]


async def test_t18_the_top_frame_numbers_its_refs_with_a_prefix_of_its_own_from_the_second_page_of_a_tab_on() -> None:
    """The ref grammar `parse_ref` reads.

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
            top, inner = parse_ref(ref_of(result, "button", "Top")), parse_ref(ref_of(result, "button", "Inner"))
            assert top is not None
            assert inner is not None
            frames.append((top[0], inner[0]))
        tops = [top for top, _ in frames]
        assert tops[0] == 0
        assert len(set(tops)) == 3
        assert all(inner != top for top, inner in frames)
