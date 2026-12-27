"""The local lab page: the record of every address the browser asked for, oldest first, with its query."""

from __future__ import annotations

import urllib.request

from tests.support.local_page_lab import LocalPageLab


def test_it_records_each_address_the_browser_asked_for_in_order_with_its_query() -> None:
    with LocalPageLab("<p>lab</p>") as lab:
        for address in (lab.url, f"{lab.url}?step=2"):
            with urllib.request.urlopen(address, timeout=10) as response:  # noqa: S310 - the lab page on loopback
                response.read()

    assert lab.requested_paths() == ["/", "/?step=2"]
