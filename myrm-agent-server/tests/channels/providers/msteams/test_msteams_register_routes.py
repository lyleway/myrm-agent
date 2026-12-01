"""Registering the Teams webhook route: one POST route for a real registrar, nothing (and a warning) for any other."""

from __future__ import annotations

import logging

import pytest

from app.channels.protocols.route_registrar import HttpMethod
from app.channels.providers.msteams import MSTeamsChannel
from app.channels.testing.route_testing import MockRouteRegistrar


def _channel() -> MSTeamsChannel:
    return MSTeamsChannel(app_id="test_app_id", app_password="test_app_password")


def test_the_webhook_route_is_registered_once_as_a_post() -> None:
    registrar = MockRouteRegistrar()

    _channel().register_routes(registrar)

    assert [(route.method, route.path) for route in registrar.registered_routes] == [(HttpMethod.POST, "webhook")]


def test_an_object_that_is_no_route_registrar_registers_nothing_and_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        _channel().register_routes(object())

    assert "registrar does not implement RouteRegistrar" in caplog.text
