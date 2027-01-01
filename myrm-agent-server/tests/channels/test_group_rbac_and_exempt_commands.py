"""Unit tests for Group Ingress RBAC, Confused Deputy Mitigation, and Exempt Diagnostic Commands.

Covers:
1. Exempt read-only diagnostic commands (/status, /quota, /help) bypassing daily quota.
2. Group ingress sender identity resolution:
   - Unpaired sender in enabled group gets guest UID and METADATA_GUEST_TURN_KEY=1.
   - Paired member gets paired_member UID with daily quota check.
   - Paired member exceeded quota blocked on normal message but allowed on diagnostic commands.
   - Paired admin gets sandbox UID with owner privileges.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.channels.protocols.pairing import DmPolicy, PairingRole, PairingStatus
from app.channels.routing.policy_resolver import PolicyResolver
from app.channels.routing.router import AgentRouter
from app.channels.types import METADATA_GUEST_TURN_KEY, InboundMessage


class TestGroupRbacAndExemptCommands:
    """Test suite for group sender-scoped RBAC and quota bypass for diagnostic commands."""

    @pytest.mark.asyncio
    async def test_exempt_diagnostic_commands_bypass_dm_quota(self) -> None:
        mock_pairing = MagicMock()
        mock_pairing.resolve = AsyncMock(return_value="paired_member_telegram_u1")
        mock_pairing.get_pairing_detail = AsyncMock(return_value=(PairingStatus.ACTIVE, PairingRole.MEMBER, 5))
        mock_pairing.touch_display_name = AsyncMock()

        mock_policy = MagicMock()
        mock_policy.get_dm_policy = AsyncMock(return_value=DmPolicy.OPEN)
        mock_fx = MagicMock()

        resolver = PolicyResolver(
            pairing=mock_pairing,
            policy=mock_policy,
            context_buffer=MagicMock(),
            fx=mock_fx,
            get_channel=lambda ch: None,
        )

        msg = InboundMessage(
            channel="telegram",
            sender_id="u1",
            content="/status my quota check",
        )

        with patch(
            "app.database.repositories.channel_message_repo.ChannelMessageRepository.get_daily_trigger_count",
            new_callable=AsyncMock,
            return_value=10,
        ):
            resolved = await resolver.resolve_dm_user(msg)
            assert resolved == "paired_member_telegram_u1"
            mock_fx.send_quota_exceeded_reply.assert_not_called()

    @pytest.mark.asyncio
    async def test_group_ingress_sender_scoped_rbac_and_confused_deputy(self) -> None:
        mock_pairing = MagicMock()
        mock_pairing.resolve = AsyncMock(
            side_effect=lambda ch, sender: {
                "admin_user": "sandbox",
                "member_user": "paired_member_slack_member_user",
            }.get(sender, None)
        )
        mock_pairing.get_pairing_detail = AsyncMock(return_value=(PairingStatus.ACTIVE, PairingRole.MEMBER, 10))

        mock_policy = MagicMock()
        from app.channels.protocols.pairing import GroupPolicy

        mock_policy.get_group_policy = AsyncMock(return_value=GroupPolicy.OPEN)
        mock_policy.get_default_user_id = AsyncMock(return_value="sandbox")
        mock_policy.get_enabled_groups = AsyncMock(return_value={"group_123"})
        mock_policy.get_free_response_chats = AsyncMock(return_value=set())
        mock_fx = MagicMock()
        mock_fx.send_quota_exceeded_reply = AsyncMock()
        mock_cb = MagicMock()
        mock_cb.drain_async = AsyncMock(return_value=[])

        resolver = PolicyResolver(
            pairing=mock_pairing,
            policy=mock_policy,
            context_buffer=mock_cb,
            fx=mock_fx,
            get_channel=lambda ch: None,
        )

        # 1. Unpaired sender in enabled group -> Guest turn, stripped of bash/sandbox privileges
        guest_msg = InboundMessage(
            channel="slack",
            chat_id="group_123",
            sender_id="unknown_guest",
            content="@bot hello",
            mentioned=True,
        )
        res = await resolver.resolve_group_user(guest_msg)
        assert res is not None
        uid, out_msg = res
        assert uid == "guest_slack_unknown_guest"
        assert (out_msg.metadata or {}).get(METADATA_GUEST_TURN_KEY) == "1"

        # 2. Member sender in enabled group -> paired_member scoped
        member_msg = InboundMessage(
            channel="slack",
            chat_id="group_123",
            sender_id="member_user",
            content="@bot help me",
            mentioned=True,
        )
        with patch(
            "app.database.repositories.channel_message_repo.ChannelMessageRepository.get_daily_trigger_count",
            new_callable=AsyncMock,
            return_value=2,
        ):
            res_member = await resolver.resolve_group_user(member_msg)
            assert res_member is not None
            mem_uid, _ = res_member
            assert mem_uid == "paired_member_slack_member_user"

        # 3. Member exceeded quota in group with non-exempt message -> Blocked
        exceeded_member_msg = InboundMessage(
            channel="slack",
            chat_id="group_123",
            sender_id="member_user",
            content="@bot do expensive task",
            mentioned=True,
        )
        with patch(
            "app.database.repositories.channel_message_repo.ChannelMessageRepository.get_daily_trigger_count",
            new_callable=AsyncMock,
            return_value=10,
        ):
            res_exceeded = await resolver.resolve_group_user(exceeded_member_msg)
            assert res_exceeded is None
            mock_fx.send_quota_exceeded_reply.assert_called_once_with(exceeded_member_msg, 10)

        # 4. Member exceeded quota in group with /quota -> Allowed
        quota_check_msg = InboundMessage(
            channel="slack",
            chat_id="group_123",
            sender_id="member_user",
            content="@bot /quota",
            mentioned=True,
        )
        with patch(
            "app.database.repositories.channel_message_repo.ChannelMessageRepository.get_daily_trigger_count",
            new_callable=AsyncMock,
            return_value=10,
        ):
            res_quota = await resolver.resolve_group_user(quota_check_msg)
            assert res_quota is not None
            q_uid, _ = res_quota
            assert q_uid == "paired_member_slack_member_user"

        # 5. Admin sender in enabled group -> Sandbox owner privileges
        admin_msg = InboundMessage(
            channel="slack",
            chat_id="group_123",
            sender_id="admin_user",
            content="@bot restart service",
            mentioned=True,
        )
        res_admin = await resolver.resolve_group_user(admin_msg)
        assert res_admin is not None
        adm_uid, _ = res_admin
        assert adm_uid == "sandbox"

    @pytest.mark.asyncio
    async def test_over_quota_message_is_ledgered_only_as_trigger(self) -> None:
        """A message refused for quota was still addressed to the bot.

        The ledger keeps it as a trigger row and never as chatter, so observed context cannot replay a turned-away
        sender's text into another turn's prompt.
        """
        from app.channels.protocols.pairing import GroupPolicy

        mock_pairing = MagicMock()
        mock_pairing.resolve = AsyncMock(return_value="paired_member_slack_member_user")
        mock_pairing.get_pairing_detail = AsyncMock(return_value=(PairingStatus.ACTIVE, PairingRole.MEMBER, 10))

        mock_policy = MagicMock()
        mock_policy.get_group_policy = AsyncMock(return_value=GroupPolicy.OPEN)
        mock_policy.get_default_user_id = AsyncMock(return_value="sandbox")
        mock_policy.get_enabled_groups = AsyncMock(return_value={"group_123"})
        mock_policy.get_free_response_chats = AsyncMock(return_value=set())
        mock_fx = MagicMock()
        mock_fx.send_quota_exceeded_reply = AsyncMock()
        mock_cb = MagicMock()
        mock_cb.drain_async = AsyncMock(return_value=[])

        resolver = PolicyResolver(
            pairing=mock_pairing,
            policy=mock_policy,
            context_buffer=mock_cb,
            fx=mock_fx,
            get_channel=lambda ch: None,
        )
        msg = InboundMessage(
            channel="slack",
            chat_id="group_123",
            sender_id="member_user",
            content="@bot do expensive task",
            mentioned=True,
        )

        with (
            patch(
                "app.database.repositories.channel_message_repo.ChannelMessageRepository.get_daily_trigger_count",
                new_callable=AsyncMock,
                return_value=10,
            ),
            patch(
                "app.channels.routing.channel_data_plane.ChannelDataPlaneService.record_inbound",
                new_callable=AsyncMock,
            ) as mock_record,
        ):
            assert await resolver.resolve_group_user(msg) is None
            await asyncio.sleep(0)

        mock_fx.send_quota_exceeded_reply.assert_called_once_with(msg, 10)
        mock_record.assert_called_once()
        assert mock_record.call_args.kwargs["is_trigger"] is True

    @pytest.mark.asyncio
    async def test_quota_command_direct_output_zero_llm(self) -> None:
        """Assert /quota yields direct local card and 0 LLM executor calls."""
        bus = MagicMock()
        bus.publish_outbound = AsyncMock()
        bus.get_channel = MagicMock(return_value=None)

        pairing = MagicMock()
        pairing.get_pairing_detail = AsyncMock(return_value=(PairingStatus.ACTIVE, PairingRole.MEMBER, 15))
        pairing.resolve = AsyncMock(return_value="paired_member_slack_user1")
        pairing.touch_display_name = AsyncMock()

        executor = MagicMock()
        executor.execute_stream = MagicMock()

        policy = MagicMock()
        policy.get_dm_policy = AsyncMock(return_value=DmPolicy.OPEN)

        router = AgentRouter(
            bus=bus,
            pairing_store=pairing,
            agent_executor=executor,
            policy_provider=policy,
        )

        msg = InboundMessage(
            channel="slack",
            sender_id="user1",
            chat_id="chat1",
            content="/quota",
        )

        with patch(
            "app.database.repositories.channel_message_repo.ChannelMessageRepository.get_daily_trigger_count",
            new_callable=AsyncMock,
            return_value=7,
        ):
            resolved = router._registry.resolve(msg.content)
            assert resolved is not None
            dispatched = await router._dispatch_resolved(msg, resolved)
            assert dispatched is True
            for _ in range(50):
                if bus.publish_outbound.called:
                    break
                await asyncio.sleep(0.02)

        # 1. Zero LLM executor call
        executor.execute_stream.assert_not_called()

        # 2. Outbound message delivered
        bus.publish_outbound.assert_called_once()
        sent_outbound = bus.publish_outbound.call_args[0][0]
        assert "user1" in sent_outbound.content
        assert "member" in sent_outbound.content
        assert "7" in sent_outbound.content
        assert "15" in sent_outbound.content
        assert "00:00 UTC" in sent_outbound.content
        assert "08:00" in sent_outbound.content
        assert "█" in sent_outbound.content

    @pytest.mark.asyncio
    async def test_quota_command_guest_unlimited_zero_llm(self) -> None:
        """Assert unpaired guest gets unlimited display without hitting LLM."""
        bus = MagicMock()
        bus.publish_outbound = AsyncMock()
        bus.get_channel = MagicMock(return_value=None)

        pairing = MagicMock()
        pairing.get_pairing_detail = AsyncMock(return_value=None)
        pairing.resolve = AsyncMock(return_value=None)

        executor = MagicMock()
        executor.execute_stream = MagicMock()

        router = AgentRouter(
            bus=bus,
            pairing_store=pairing,
            agent_executor=executor,
        )

        msg = InboundMessage(
            channel="telegram",
            sender_id="guest_999",
            chat_id="chat_999",
            content="/quota",
        )

        with patch(
            "app.database.repositories.channel_message_repo.ChannelMessageRepository.get_daily_trigger_count",
            new_callable=AsyncMock,
            return_value=0,
        ):
            resolved = router._registry.resolve(msg.content)
            assert resolved is not None
            dispatched = await router._dispatch_resolved(msg, resolved)
            assert dispatched is True
            for _ in range(50):
                if bus.publish_outbound.called:
                    break
                await asyncio.sleep(0.02)

        executor.execute_stream.assert_not_called()
        bus.publish_outbound.assert_called_once()
        sent_outbound = bus.publish_outbound.call_args[0][0]
        assert "guest_999" in sent_outbound.content
        assert "guest" in sent_outbound.content
        assert "00:00 UTC" in sent_outbound.content

    @pytest.mark.asyncio
    async def test_quota_command_with_mention_prefix_in_group(self) -> None:
        """Assert @bot /quota in group chat is resolved and outputs directly with 0 LLM calls."""
        bus = MagicMock()
        bus.publish_outbound = AsyncMock()
        bus.get_channel = MagicMock(return_value=None)

        pairing = MagicMock()
        pairing.get_pairing_detail = AsyncMock(return_value=(PairingStatus.ACTIVE, PairingRole.MEMBER, 20))
        pairing.resolve = AsyncMock(return_value="paired_member_slack_user2")

        executor = MagicMock()
        executor.execute_stream = MagicMock()

        router = AgentRouter(
            bus=bus,
            pairing_store=pairing,
            agent_executor=executor,
        )

        msg = InboundMessage(
            channel="slack",
            sender_id="user2",
            chat_id="group_abc",
            content="@mybot /quota",
            is_group=True,
            mentioned=True,
        )

        with patch(
            "app.database.repositories.channel_message_repo.ChannelMessageRepository.get_daily_trigger_count",
            new_callable=AsyncMock,
            return_value=5,
        ):
            resolved = router._registry.resolve(msg.content)
            assert resolved is not None
            assert resolved.command_def.name == "quota"
            dispatched = await router._dispatch_resolved(msg, resolved)
            assert dispatched is True
            await asyncio.sleep(0.05)

        executor.execute_stream.assert_not_called()
        bus.publish_outbound.assert_called_once()
        sent_outbound = bus.publish_outbound.call_args[0][0]
        assert "user2" in sent_outbound.content
        assert "5" in sent_outbound.content
        assert "20" in sent_outbound.content
        assert "█" in sent_outbound.content

    def test_progress_bar_and_countdown_functions(self) -> None:
        """Verify progress bar formatting and countdown calculation."""
        from app.channels.routing.commands.router_commands.quota import (
            calculate_quota_countdown,
            render_progress_bar,
        )

        assert render_progress_bar(5, 10, width=10) == "[█████░░░░░] 50%"
        assert render_progress_bar(10, 10, width=10) == "[██████████] 100%"
        assert render_progress_bar(0, 10, width=10) == "[░░░░░░░░░░] 0%"
        assert render_progress_bar(12, 10, width=10) == "[██████████] 100%"
        assert render_progress_bar(5, 0) == ""

        hours, minutes = calculate_quota_countdown()
        assert 0 <= hours <= 24
        assert 0 <= minutes <= 59

    def test_daily_quota_exceeded_and_cmd_quota_locale(self) -> None:
        """Verify all locales contain cmd_quota and /quota hint in daily_quota_exceeded."""
        from app.channels.i18n import get_text
        from app.channels.types import InboundMessage

        for lang in ("zh-CN", "en"):
            msg = InboundMessage(
                channel="slack",
                sender_id="u1",
                chat_id="c1",
                content="hi",
                metadata={"lang": lang},
            )
            cmd_quota = get_text(msg, "cmd_quota")
            assert cmd_quota and not cmd_quota.startswith("cmd_quota")

            exceeded = get_text(msg, "daily_quota_exceeded", quota=20)
            assert "/quota" in exceeded
