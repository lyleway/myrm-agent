"""A scripted page for the Navigator unit tests.

[INPUT]
- unittest.mock (POS: doubles of the patchright page, its response and its request)

[OUTPUT]
- create_mock_page: a page whose goto answers with a response of a given address, status and title

[POS]
Test support for the Navigator unit tests: ``Navigator.goto`` only talks to ``page.goto``, ``page.title``,
``page.url``, ``page.evaluate``, ``page.is_closed``, ``page.wait_for_load_state`` and the route methods of the SSRF
guard, so the double scripts exactly that surface.
"""

from unittest.mock import AsyncMock, MagicMock


def _apply_ssrf_guard_stubs(mock_page: MagicMock) -> None:
    """Attach async stubs required by SSRF guard route interception."""
    mock_page.route = AsyncMock()
    mock_page.unroute = AsyncMock()
    mock_page.main_frame = MagicMock()


def create_mock_page(url: str = "http://example.com", status: int = 200, title: str = "Test Page") -> MagicMock:
    """创建完整配置的mock page对象"""
    mock_page = MagicMock()

    mock_request = MagicMock()
    mock_request.url = url
    mock_request.redirected_from = None

    mock_response = MagicMock()
    mock_response.status = status
    mock_response.request = mock_request

    mock_page.goto = AsyncMock(return_value=mock_response)
    mock_page.wait_for_load_state = AsyncMock()
    mock_page.title = AsyncMock(return_value=title)
    mock_page.url = url
    mock_page.evaluate = AsyncMock(return_value=None)
    mock_page.is_closed = MagicMock(return_value=False)
    _apply_ssrf_guard_stubs(mock_page)
    return mock_page
