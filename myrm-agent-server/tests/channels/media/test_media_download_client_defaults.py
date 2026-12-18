"""MediaDownloader takes only a client without default headers of its own.

The URLs it fetches come from message content, so a credential set as a default header on the client it is given would be
sent to whatever host such a URL (or one of its redirects) names. The constructor refuses that client and names the
headers, never their values.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import httpx
import pytest

from app.channels.media import MediaDownloader


@pytest.mark.parametrize("header", ["Authorization", "access_token", "X-Goog-Api-Key", "Content-Type"])
async def test_a_client_with_a_default_header_is_refused_and_the_value_stays_out_of_the_message(header: str) -> None:
    secret = "s3cret-value-123"
    async with httpx.AsyncClient(headers={header: secret}) as client:
        with pytest.raises(ValueError, match="without default headers") as refusal:
            MediaDownloader(http_client=client)

    assert header.lower() in str(refusal.value)
    assert secret not in str(refusal.value)


async def test_every_default_header_is_named() -> None:
    async with httpx.AsyncClient(headers={"X-First": "1", "X-Second": "2", "User-Agent": "Myrm"}) as client:
        with pytest.raises(ValueError, match="x-first") as refusal:
            MediaDownloader(http_client=client)

    assert "x-second" in str(refusal.value)
    assert "user-agent" not in str(refusal.value)


async def test_a_client_that_carries_only_the_headers_httpx_sets_is_accepted() -> None:
    async with httpx.AsyncClient() as plain, httpx.AsyncClient(headers={"User-Agent": "Myrm"}) as named:
        assert MediaDownloader(http_client=plain) is not None
        assert MediaDownloader(http_client=named) is not None


def test_a_stand_in_client_is_accepted() -> None:
    assert MediaDownloader(http_client=MagicMock()) is not None


async def test_the_client_the_downloader_makes_for_itself_passes_its_own_check() -> None:
    async with MediaDownloader() as own:
        assert own._http is not None
        assert MediaDownloader(http_client=own._http) is not None
