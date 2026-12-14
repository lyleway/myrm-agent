"""The acp.Agent methods the scripted agent does not serve, each answering method-not-found as a missing one would.

The SDK routes every protocol method to the member of the same name and answers a method whose member is missing with
method-not-found. These members give that answer themselves, so the scripted agent satisfies the whole protocol without a
cast. They are a mixin of ``MockAcpAgent``, which defines the methods it serves.
"""

from __future__ import annotations

from typing import NoReturn

from acp import AGENT_METHODS, RequestError


class RefusedAgentMethods:
    """The protocol methods that no scripted scenario serves."""

    async def list_providers(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["providers_list"])

    async def set_provider(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["providers_set"])

    async def disable_provider(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["providers_disable"])

    async def logout(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["logout"])

    async def mcp_message(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["mcp_message"])

    async def notify_mcp(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["mcp_message"])

    async def start_nes(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["nes_start"])

    async def suggest_nes(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["nes_suggest"])

    async def close_nes(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["nes_close"])

    async def accept_nes(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["nes_accept"])

    async def reject_nes(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["nes_reject"])

    async def did_open(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["document_did_open"])

    async def did_change(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["document_did_change"])

    async def did_close(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["document_did_close"])

    async def did_save(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["document_did_save"])

    async def did_focus(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["document_did_focus"])

    async def fork_session(self, *args: object, **kwargs: object) -> NoReturn:
        raise RequestError.method_not_found(AGENT_METHODS["session_fork"])
