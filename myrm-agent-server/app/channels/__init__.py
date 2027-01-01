"""Multi-platform messaging channel toolkit.

Protocol-first design: the framework defines channel abstractions,
message types, routing logic, protocols, and storage. Concrete storage backends
and agent executors are provided by the application layer via dependency
injection.

Provides:
- BaseChannel: abstract interface for all channel providers
- MessageBus: async message routing (outbound dispatch + inbound collection)
- ChannelGateway: lifecycle management, health checks, error isolation
- AgentRouter: inbound message → identity resolution → Agent execution → reply
- Protocols: PairingStore (user binding), AgentExecutor (agent invocation)
- Storage: LoginSessionStore (async login), CredentialsStore (encrypted)
- Providers: WebhookChannel, TelegramChannel (framework-level)


[INPUT]
- core.base::BaseChannel (POS: channel abstract base class)
- core.inbound_pipeline::InboundHandler (POS: callable that receives inbound messages)
- core.bus::MessageBus (POS: async message bus)
- core.gateway::ChannelGateway (POS: channel lifecycle gateway)
- protocols (POS: channel protocol definitions)
- routing.router::AgentRouter (POS: inbound message routing hub)
- storage (POS: channel credential and session storage)
- types (POS: channel message and status types)

[OUTPUT]
- BaseChannel, InboundHandler, MessageBus, ChannelGateway, AgentRouter: core channel components
- AgentExecutor, ChannelPolicyProvider, DmPolicy, GroupPolicy, PairingStore, TopicManager: protocols
- CredentialsStore, InMemorySessionStore, LoginSessionData, LoginSessionStoreProtocol: storage
- ChannelCapabilities, ChannelStatus, CronContext, InboundMessage, etc.: message and status types

[POS]
Channels toolkit entry point. Aggregates channel abstractions, message bus, gateway,
routing, protocols, storage, and type definitions for multi-platform messaging.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.channels.core.base import BaseChannel
    from app.channels.core.bus import MessageBus
    from app.channels.core.gateway import ChannelGateway
    from app.channels.core.inbound_pipeline import InboundHandler
    from app.channels.protocols import (
        AgentExecutor,
        ChannelPolicyProvider,
        DmPolicy,
        GroupPolicy,
        PairingStore,
        TopicManager,
    )
    from app.channels.routing.router import AgentRouter
    from app.channels.storage import CredentialsStore, InMemorySessionStore, LoginSessionData, LoginSessionStoreProtocol
    from app.channels.types import (
        ChannelCapabilities,
        ChannelStatus,
        CronContext,
        InboundMessage,
        OutboundMessage,
        SessionKey,
        SessionPolicy,
        SessionResetMode,
        TopicContext,
        compute_daily_epoch,
        extract_cron_context,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "AgentExecutor": ("app.channels.protocols", "AgentExecutor"),
    "AgentRouter": ("app.channels.routing.router", "AgentRouter"),
    "BaseChannel": ("app.channels.core.base", "BaseChannel"),
    "ChannelCapabilities": ("app.channels.types", "ChannelCapabilities"),
    "ChannelGateway": ("app.channels.core.gateway", "ChannelGateway"),
    "ChannelPolicyProvider": ("app.channels.protocols", "ChannelPolicyProvider"),
    "ChannelStatus": ("app.channels.types", "ChannelStatus"),
    "CredentialsStore": ("app.channels.storage", "CredentialsStore"),
    "CronContext": ("app.channels.types", "CronContext"),
    "DmPolicy": ("app.channels.protocols", "DmPolicy"),
    "GroupPolicy": ("app.channels.protocols", "GroupPolicy"),
    "InMemorySessionStore": ("app.channels.storage", "InMemorySessionStore"),
    "InboundHandler": ("app.channels.core.inbound_pipeline", "InboundHandler"),
    "InboundMessage": ("app.channels.types", "InboundMessage"),
    "LoginSessionData": ("app.channels.storage", "LoginSessionData"),
    "LoginSessionStoreProtocol": ("app.channels.storage", "LoginSessionStoreProtocol"),
    "MessageBus": ("app.channels.core.bus", "MessageBus"),
    "OutboundMessage": ("app.channels.types", "OutboundMessage"),
    "PairingStore": ("app.channels.protocols", "PairingStore"),
    "SessionKey": ("app.channels.types", "SessionKey"),
    "SessionPolicy": ("app.channels.types", "SessionPolicy"),
    "SessionResetMode": ("app.channels.types", "SessionResetMode"),
    "TopicContext": ("app.channels.types", "TopicContext"),
    "TopicManager": ("app.channels.protocols", "TopicManager"),
    "compute_daily_epoch": ("app.channels.types", "compute_daily_epoch"),
    "extract_cron_context": ("app.channels.types", "extract_cron_context"),
}

__all__ = [
    "AgentExecutor",
    "AgentRouter",
    "BaseChannel",
    "ChannelCapabilities",
    "ChannelGateway",
    "ChannelPolicyProvider",
    "ChannelStatus",
    "CredentialsStore",
    "CronContext",
    "DmPolicy",
    "GroupPolicy",
    "InMemorySessionStore",
    "InboundHandler",
    "InboundMessage",
    "LoginSessionData",
    "LoginSessionStoreProtocol",
    "MessageBus",
    "OutboundMessage",
    "PairingStore",
    "SessionKey",
    "SessionPolicy",
    "SessionResetMode",
    "TopicContext",
    "TopicManager",
    "compute_daily_epoch",
    "extract_cron_context",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
