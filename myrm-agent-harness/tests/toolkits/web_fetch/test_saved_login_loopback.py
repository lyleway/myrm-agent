"""Saved logins through the whole fetch chain: a real FetchEngine, a real encrypted SessionVault, loopback sites.

A site that keeps a page behind its sign-in answers an anonymous request with a redirect to its login page. When the
vault holds the login saved for that site, the same request carries the cookie and the page is delivered; when it holds
none, or one the site no longer accepts, the engine remembers a sign-in wall. The cookie belongs to the host it was
saved for: a redirect to another host does not carry it along. The assertions are on what each origin was asked and on
what the engine delivered, so a fetcher that stops sending the cookie, or sends it too widely, fails here.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.documents import Document

from myrm_agent_harness.toolkits.browser.session_vault import SessionVault
from myrm_agent_harness.toolkits.browser.session_vault.backends.file_backend import FileVaultBackend
from myrm_agent_harness.toolkits.web_fetch.engine import FetchEngine
from myrm_agent_harness.toolkits.web_fetch.engine.types import FailureKind
from tests.toolkits.browser._redirect_servers import Gated, Reply, redirect, serve

_HOME = "127.0.0.1"
# Another host name for the same machine: a cookie saved for _HOME does not belong to it.
_ELSEWHERE = "localhost"
_ISSUED = "3f9c1e5a7b"
_ISSUED_COOKIE = f"sid={_ISSUED}"
_VAULT_KEY = bytes(range(32))

_SENTENCE = "Membership renewals rose in every region this quarter, led by referrals from existing members."
_MEMBERS_LEAD = "Members report."
_CLEAN_LEAD = "Reached without the login."
_LEAKED_LEAD = "Reached with the login."


def _page(lead: str) -> bytes:
    """An article of twelve paragraphs, each opening with ``lead`` so a test can tell which page it was handed."""
    paragraphs = "".join(f"<p>{lead} {_SENTENCE}</p>" for _ in range(12))
    return f"<html><head><title>Page</title></head><body><article><h1>Page</h1>{paragraphs}</article></body></html>".encode()


async def _vault_holding(vault_dir: Path, login: str | None) -> SessionVault:
    """A real encrypted vault; with ``login`` it holds that cookie for ``_HOME`` in the shape the browser saves it."""
    vault = SessionVault(FileVaultBackend(vault_dir), _VAULT_KEY)
    if login is not None:
        cookie = {
            "name": "sid",
            "value": login,
            "domain": _HOME,
            "path": "/",
            "expires": -1,
            "httpOnly": True,
            "secure": False,
            "sameSite": "Lax",
        }
        await vault.save(_HOME, {"cookies": [cookie], "origins": []})
    return vault


async def _read_members_page(
    tmp_path: Path, login: str | None
) -> tuple[Document | None, tuple[FailureKind, str] | None, list[str]]:
    """Crawl the members-only page of a site that accepts the cookie ``_ISSUED_COOKIE`` and sends anyone else to /login."""
    vault = await _vault_holding(tmp_path / "vault", login)
    engine = FetchEngine(allow_private_networks=True, session_vault=vault)
    routes = {
        "/members/report": Gated(
            "Cookie", _ISSUED_COOKIE, Reply(body=_page(_MEMBERS_LEAD)), redirect("/login?next=%2Fmembers%2Freport")
        ),
        "/login": Reply(body=_page("Sign in.")),
    }
    try:
        with serve(routes, host=_HOME) as site:
            url = site.url("/members/report")
            doc = await engine.crawl(url, allow_escalation=False)
            return doc, engine.get_failure_reason(url), site.paths()
    finally:
        await engine.shutdown()


async def test_a_page_behind_a_sign_in_is_read_with_the_login_the_vault_holds(tmp_path: Path) -> None:
    doc, failure, visited = await _read_members_page(tmp_path, _ISSUED)

    assert doc is not None and failure is None
    assert doc.page_content.count(_MEMBERS_LEAD) == 12
    assert visited == ["/members/report"]


async def test_the_same_page_is_a_sign_in_wall_when_the_vault_holds_no_login(tmp_path: Path) -> None:
    doc, failure, visited = await _read_members_page(tmp_path, None)

    assert doc is None
    assert failure == ("needs_login", "Redirected to a sign-in page (/login)")
    assert visited == ["/members/report", "/login"]


async def test_a_saved_login_the_site_no_longer_accepts_is_a_sign_in_wall_again(tmp_path: Path) -> None:
    """A login the site refuses opens nothing: the page is the same sign-in wall as with no saved login at all."""
    doc, failure, visited = await _read_members_page(tmp_path, "revoked-by-the-site")

    assert doc is None
    assert failure == ("needs_login", "Redirected to a sign-in page (/login)")
    assert visited == ["/members/report", "/login"]


async def test_a_saved_login_is_not_carried_to_the_other_host_a_redirect_leads_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The login was saved for one host: a redirect to another host reaches it without the cookie."""
    # Local mode refuses a redirect from one private origin to another; the operator's allow-list lets this one through.
    monkeypatch.setenv("MYRM_ALLOWED_INTERNAL_HOSTS", _ELSEWHERE)
    vault = await _vault_holding(tmp_path / "vault", _ISSUED)
    engine = FetchEngine(allow_private_networks=True, session_vault=vault)
    landing = {
        "/landing": Gated("Cookie", _ISSUED_COOKIE, Reply(body=_page(_LEAKED_LEAD)), Reply(body=_page(_CLEAN_LEAD)))
    }
    try:
        with serve(landing, host=_ELSEWHERE) as elsewhere:
            go = {"/go": Gated("Cookie", _ISSUED_COOKIE, redirect(elsewhere.url("/landing")), redirect("/login"))}
            with serve(go, host=_HOME) as home:
                doc = await engine.crawl(home.url("/go"), allow_escalation=False)
    finally:
        await engine.shutdown()

    # Without the cookie the home site would have sent the reader to /login and never reached the other host.
    assert doc is not None
    assert doc.page_content.count(_CLEAN_LEAD) == 12
    assert _LEAKED_LEAD not in doc.page_content
    assert home.paths() == ["/go"]
    assert elsewhere.paths() == ["/landing"]
