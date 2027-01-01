"""Lazy channel loading and synthesized catalog status tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.channels.protocols.inbound_profile import CHANNEL_INBOUND_SPECS
from app.channels.providers.voice_channel import VoiceCallChannel
from app.channels.types import ChannelIssue, ChannelStatus, IssueKind, IssueSeverity
from app.core.channel_bridge import channel_factory
from app.core.channel_bridge.channel_factory import _has_configured_credentials, create_all_channels
from app.core.channel_bridge.credential_spec import load_many_from_db
from app.core.infra.ingress_requirement import IngressRequirementSnapshot


def test_voice_credentials_use_the_frontend_key() -> None:
    assert VoiceCallChannel.credential_spec is not None
    assert VoiceCallChannel.credential_spec.config_key == "voiceCredentials"
    assert CHANNEL_INBOUND_SPECS["voice"].config_key == "voiceCredentials"


def test_configured_credentials_ignore_the_toggle_flag() -> None:
    assert _has_configured_credentials({"enabled": True}) is False
    assert _has_configured_credentials({"enabled": False, "botToken": ""}) is False
    assert _has_configured_credentials({"botToken": "token"}) is True


@pytest.mark.asyncio
async def test_create_all_channels_loads_only_configured_enabled_channels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = {
        "telegramCredentials": {"botToken": "token", "enabled": True},
        "slackCredentials": {"botToken": "token", "enabled": False},
        "feishuCredentials": {"enabled": True},
    }
    create_mock = AsyncMock(return_value={"telegram": MagicMock(name="telegram-channel")})

    monkeypatch.setattr(channel_factory, "registered_names", lambda: frozenset({"telegram", "slack", "feishu"}))
    monkeypatch.setattr(channel_factory, "load_many_from_db", AsyncMock(return_value=stored))
    monkeypatch.setattr(channel_factory, "create_channels", create_mock)
    monkeypatch.setattr("app.core.channel_bridge.providers.chat.ChatChannel", MagicMock(name="chat-channel"))
    monkeypatch.setattr("app.channels.providers.webhook.WebhookChannel", MagicMock(name="webhook-channel"))

    yielded = [channel async for channel in create_all_channels()]

    assert len(yielded) == 3
    create_mock.assert_awaited_once()
    assert create_mock.await_args.kwargs["names"] == frozenset({"telegram"})
    assert create_mock.await_args.kwargs["skip_empty"] is True


@pytest.mark.asyncio
async def test_load_many_from_db_returns_empty_without_keys() -> None:
    assert await load_many_from_db([]) == {}


@pytest.mark.asyncio
async def test_list_channel_status_synthesizes_catalog_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.channels.router.channels import list_channel_status

    gateway = MagicMock()
    gateway.get_status.return_value = {"webhook": ChannelStatus.RUNNING}
    gateway.bus.get_channel.return_value = None
    gateway.collect_all_issues.return_value = {}
    dependency_issue = ChannelIssue(
        kind=IssueKind.DEPENDENCY,
        severity=IssueSeverity.ERROR,
        message="discord.py not installed",
        fix="uv sync --extra channels-sdk",
    )
    monkeypatch.setattr("app.core.channel_bridge.channel_gateway", gateway)
    monkeypatch.setattr(
        "app.channels.providers.registry.probe_sdk_channel_issues",
        lambda: {"discord": [dependency_issue]},
    )
    monkeypatch.setattr(
        "app.core.infra.ingress_requirement.resolve_ingress_requirement",
        AsyncMock(return_value=IngressRequirementSnapshot(required=False, has_public_ingress=True)),
    )
    monkeypatch.setattr(
        "app.core.infra.ingress_requirement.supplement_ingress_issues",
        lambda _name, issues, _snapshot: issues,
    )

    entries = {item.name: item for item in await list_channel_status()}

    assert entries["webhook"].status == "running"
    assert entries["discord"].status == "unavailable"
    assert entries["telegram"].status == "disabled"
    assert entries["telegram"].display_name == "Telegram"
    assert entries["feishu"].status == "disabled"
    assert entries["matrix"].status == "disabled"
    assert entries["voice"].status == "disabled"


def test_every_credentialed_builtin_matches_the_registry_config_key() -> None:
    from app.channels.providers import registry

    mismatches: dict[str, tuple[str | None, str | None]] = {}
    for name, spec in registry._BUILTIN_SPECS.items():
        cls = registry.get_channel_class_safe(name)
        if cls is None or cls.credential_spec is None:
            continue
        if spec.config_key != cls.credential_spec.config_key:
            mismatches[name] = (spec.config_key, cls.credential_spec.config_key)
    assert mismatches == {}


def test_sdk_probe_does_not_import_provider_modules() -> None:
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    script = (
        "import json, sys; "
        "from app.channels.providers.registry import probe_sdk_channel_issues; "
        "probe_sdk_channel_issues(); "
        "loaded = sorted(m for m in sys.modules if m.startswith('app.channels.providers.') "
        "and m not in ('app.channels.providers.registry',)); "
        "print('RESULT ' + json.dumps(loaded))"
    )
    server_root = Path(__file__).resolve().parents[3]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(server_root), str(server_root.parent / "myrm-agent-harness" / "src")])
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=server_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    line = next(line for line in done.stdout.splitlines() if line.startswith("RESULT "))
    assert json.loads(line.removeprefix("RESULT ")) == []


@pytest.mark.asyncio
async def test_custom_channels_still_load_and_respect_the_enabled_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.channels.providers.registry import ChannelSpec

    spec = ChannelSpec(".webhook", "WebhookChannel", "Custom", config_key="customCredentials")
    custom_channel = MagicMock(name="custom-channel")
    custom_channel.credential_spec = MagicMock(config_key="customCredentials")
    custom_channel._status = ChannelStatus.IDLE
    create_mock = AsyncMock(return_value={"custom_demo": custom_channel})

    monkeypatch.setattr(channel_factory, "registered_names", lambda: frozenset({"custom_demo"}))
    monkeypatch.setattr(channel_factory, "get_channel_spec", lambda name: spec if name == "custom_demo" else None)
    monkeypatch.setattr(channel_factory, "load_many_from_db", AsyncMock(return_value={}))
    monkeypatch.setattr(channel_factory, "create_channels", create_mock)
    monkeypatch.setattr("app.core.channel_bridge.providers.chat.ChatChannel", MagicMock(name="chat-channel"))
    monkeypatch.setattr("app.channels.providers.webhook.WebhookChannel", MagicMock(name="webhook-channel"))

    yielded = [channel async for channel in create_all_channels()]

    assert len(yielded) == 3
    create_mock.assert_awaited_once()
    assert create_mock.await_args.kwargs["names"] == frozenset({"custom_demo"})
    assert create_mock.await_args.kwargs["skip_empty"] is False
    assert custom_channel._status == ChannelStatus.DISABLED
