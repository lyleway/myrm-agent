"""Unit tests for the origin binding of a saved session: the origin a save takes and the origin a restore injects."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.session.origin_visits import origin_visit_log
from myrm_agent_harness.toolkits.browser.session.session_persistence import SessionPersistence
from tests.toolkits.browser._session_persistence_support import EXAMPLE_ORIGIN, MockSessionEntry, make_context


class TestSessionPersistenceOrigin:
    """A session is bound to the origin its login was made on."""

    @pytest.mark.asyncio
    async def test_save_binds_the_session_to_its_origin_and_keeps_only_that_origins_storage(self):
        """Another site's localStorage in the same browser never enters the vault with this login."""
        mock_vault = MagicMock()
        mock_vault.save = AsyncMock()
        mock_context = make_context(
            {
                "cookies": [{"domain": "example.com", "name": "sid", "value": "a"}],
                "origins": [
                    {"origin": EXAMPLE_ORIGIN, "localStorage": [{"name": "token", "value": "t"}]},
                    {"origin": "https://tracker.example", "localStorage": [{"name": "id", "value": "x"}]},
                ],
            }
        )

        result = await SessionPersistence(mock_vault).save(
            mock_context, "example.com", EXAMPLE_ORIGIN, origin_loaded=True
        )

        assert "from https://example.com" in result
        saved = mock_vault.save.call_args[1]
        assert saved["origin"] == EXAMPLE_ORIGIN
        assert [bucket["origin"] for bucket in saved["storage_state"]["origins"]] == [EXAMPLE_ORIGIN]

    @pytest.mark.asyncio
    async def test_save_from_a_subdomain_page_binds_that_subdomain_origin(self):
        mock_vault = MagicMock()
        mock_vault.save = AsyncMock()
        mock_context = make_context(
            {"cookies": [{"domain": ".example.com", "name": "sid", "value": "a"}], "origins": []}
        )

        result = await SessionPersistence(mock_vault).save(
            mock_context, "example.com", "https://app.example.com", origin_loaded=True
        )

        assert "Saved encrypted session" in result
        assert mock_vault.save.call_args[1]["origin"] == "https://app.example.com"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("origin", "reason"),
        [
            (None, "no web address"),
            ("https://evil.test", "not part of 'example.com'"),
            ("https://example.com.evil.test", "not part of 'example.com'"),
        ],
    )
    async def test_save_refuses_a_page_without_an_origin_or_outside_the_domain(self, origin: str | None, reason: str):
        mock_vault = MagicMock()
        mock_vault.save = AsyncMock()
        mock_context = make_context(
            {"cookies": [{"domain": "example.com", "name": "sid", "value": "a"}], "origins": []}
        )

        result = await SessionPersistence(mock_vault).save(mock_context, "example.com", origin, origin_loaded=True)

        assert result.startswith("Error:")
        assert reason in result
        mock_vault.save.assert_not_called()

    @pytest.mark.asyncio
    async def test_restore_injects_only_the_bound_origin(self):
        mock_vault = MagicMock()
        mock_vault.load = AsyncMock(
            return_value=MockSessionEntry(
                storage_state={
                    "cookies": [],
                    "origins": [
                        {"origin": EXAMPLE_ORIGIN, "localStorage": [{"name": "token", "value": "bound-token-value"}]},
                        {
                            "origin": "https://other.example",
                            "localStorage": [{"name": "id", "value": "sibling-secret"}],
                        },
                    ],
                },
                origin=EXAMPLE_ORIGIN,
            )
        )
        mock_context = make_context({})

        result = await SessionPersistence(mock_vault).restore(mock_context, "example.com")

        mock_context.add_init_script.assert_awaited_once()
        script = mock_context.add_init_script.await_args.args[0]
        assert 'window.location.origin === "https://example.com"' in script
        assert "bound-token-value" in script
        assert "sibling-secret" not in script
        assert "other.example" not in script
        assert "1 localStorage items" in result

    @pytest.mark.asyncio
    async def test_restore_evaluates_the_script_on_open_pages_of_the_bound_origin_only(self):
        on_origin = MagicMock(url="https://example.com/app")
        on_origin.evaluate = AsyncMock()
        elsewhere = MagicMock(url="https://other.example/")
        elsewhere.evaluate = AsyncMock()
        mock_vault = MagicMock()
        mock_vault.load = AsyncMock(
            return_value=MockSessionEntry(
                storage_state={
                    "cookies": [],
                    "origins": [{"origin": EXAMPLE_ORIGIN, "localStorage": [{"name": "k", "value": "v"}]}],
                },
                origin=EXAMPLE_ORIGIN,
            )
        )
        mock_context = make_context({}, pages=[on_origin, elsewhere])

        await SessionPersistence(mock_vault).restore(mock_context, "example.com")

        on_origin.evaluate.assert_awaited_once()
        elsewhere.evaluate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_restore_of_an_unbound_session_restores_cookies_only(self):
        """A session saved before origins were bound has no origin to inject its localStorage into."""
        mock_vault = MagicMock()
        mock_vault.load = AsyncMock(
            return_value=MockSessionEntry(
                storage_state={
                    "cookies": [{"domain": "example.com", "name": "sid", "value": "a"}],
                    "origins": [{"origin": EXAMPLE_ORIGIN, "localStorage": [{"name": "k", "value": "v"}]}],
                },
                origin=None,
            )
        )
        mock_context = make_context({})

        result = await SessionPersistence(mock_vault).restore(mock_context, "example.com")

        mock_context.add_cookies.assert_awaited_once()
        mock_context.add_init_script.assert_not_awaited()
        assert "1 cookies, 0 localStorage items" in result
        assert "not bound to an origin" in result

    @pytest.mark.asyncio
    async def test_save_of_an_origin_no_document_loaded_keeps_its_stored_copy(self):
        """Before a document of the origin loads, the context holds nothing new for it: the stored copy is kept."""
        mock_vault = MagicMock()
        mock_vault.load = AsyncMock(
            return_value=MockSessionEntry(
                storage_state={
                    "cookies": [],
                    "origins": [{"origin": EXAMPLE_ORIGIN, "localStorage": [{"name": "token", "value": "stored"}]}],
                },
                origin=EXAMPLE_ORIGIN,
            )
        )
        mock_vault.save = AsyncMock()
        mock_context = make_context(
            {
                "cookies": [{"domain": "example.com", "name": "sid", "value": "a"}],
                "origins": [{"origin": EXAMPLE_ORIGIN, "localStorage": [{"name": "token", "value": "live"}]}],
            }
        )

        result = await SessionPersistence(mock_vault).save(
            mock_context, "example.com", EXAMPLE_ORIGIN, origin_loaded=False
        )

        assert "1 cookies, 1 localStorage items" in result
        saved = mock_vault.save.call_args.kwargs["storage_state"]
        assert saved["origins"] == [{"origin": EXAMPLE_ORIGIN, "localStorage": [{"name": "token", "value": "stored"}]}]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("open_on_origin", [False, True])
    async def test_restore_counts_an_earlier_visit_only_when_an_open_page_takes_the_copy(self, open_on_origin: bool):
        """A visit made before the install shows storage from before it, unless an open page of the origin takes the copy."""
        page = MagicMock(url="https://example.com/app")
        page.evaluate = AsyncMock()
        mock_vault = MagicMock()
        mock_vault.load = AsyncMock(
            return_value=MockSessionEntry(
                storage_state={
                    "cookies": [],
                    "origins": [{"origin": EXAMPLE_ORIGIN, "localStorage": [{"name": "k", "value": "v"}]}],
                },
                origin=EXAMPLE_ORIGIN,
            )
        )
        mock_context = make_context({}, pages=[page] if open_on_origin else [])
        origin_visit_log(mock_context).note(EXAMPLE_ORIGIN)

        await SessionPersistence(mock_vault).restore(mock_context, "example.com")

        assert (EXAMPLE_ORIGIN in origin_visit_log(mock_context)) is open_on_origin

    @pytest.mark.parametrize(
        ("domain", "origin", "expected"),
        [
            ("example.com", "https://example.com", True),
            ("example.com", "https://app.example.com", True),
            ("app.example.com", "https://example.com", False),
            ("example.com", "https://notexample.com", False),
            ("example.com", "https://example.com.evil.test", False),
            ("127.0.0.1:8080", "http://127.0.0.1:8080", True),
            ("[::1]:8000", "http://[::1]:8000", True),
            ("[::1]", "http://[::1]:8000", True),
            ("example.com", "http://[::1]:8000", False),
            ("[::1", "http://[::1]:8000", False),
            ("", "https://example.com", False),
        ],
    )
    def test_is_origin_for_domain(self, domain: str, origin: str, expected: bool) -> None:
        assert SessionPersistence.is_origin_for_domain(origin, domain) is expected
