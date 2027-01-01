"""Group ingress of the policy resolver: a group message becomes a trigger that starts a turn, or chatter that is kept.

[INPUT]
- channels.protocols.pairing::ChannelPolicyProvider, GroupPolicy, PairingStore (POS: identity binding and policy protocols)
- channels.routing.bot_loop_guard::BotLoopGuard (POS: bot-to-bot reply loop protection: caps admitted bot triggers per conversation)
- channels.routing.context_buffer::GroupContextBuffer (POS: group chat context accumulation buffer)
- channels.routing.message_effects::MessageEffects (POS: typing/reaction/placeholder side effects)
- channels.routing.policy_resolver_support::GroupFollowUpTracker, check_guest_mention_allowed, forwarded_identity, is_exempt_diagnostic_command, query_enabled_groups, query_group_policy, resolve_group_sender_identity, should_respond_in_group_support (POS: group policy lookups, trigger matching, sender arbitration, the diagnostic command exemption)
- channels.types::InboundMessage, ContextEntry, METADATA_GUEST_TURN_KEY (POS: core message types and metadata constants shared by every channel)
- myrm_agent_harness.api::is_alert_or_bot_sender, redact_sensitive_text (POS: bot-sender predicate and credential masking SSOT, both applied to the text kept as group context)

[OUTPUT]
- GroupIngressMixin: ``resolve_group_user`` (group message → user_id or None), ``is_group_chatter`` (the trigger verdict, taken without side effects), ``record_group_chatter`` (keeps a message that starts no turn)

[POS]
The group half of ``PolicyResolver``, mixed into it. The DM half and the shared collaborators stay in policy_resolver.py.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import uuid
from datetime import datetime, timezone

from myrm_agent_harness.api import is_alert_or_bot_sender, redact_sensitive_text

from app.channels.protocols.pairing import ChannelPolicyProvider, GroupPolicy, PairingStore
from app.channels.routing.bot_loop_guard import BotLoopGuard
from app.channels.routing.context_buffer import GroupContextBuffer
from app.channels.routing.message_effects import MessageEffects
from app.channels.routing.policy_resolver_support import (
    GroupFollowUpTracker,
    check_guest_mention_allowed,
    forwarded_identity,
    is_exempt_diagnostic_command,
    query_enabled_groups,
    query_group_policy,
    resolve_group_sender_identity,
    should_respond_in_group_support,
)
from app.channels.types import METADATA_GUEST_TURN_KEY, ContextEntry, InboundMessage

logger = logging.getLogger(__name__)


class GroupIngressMixin:
    """The group half of ``PolicyResolver``: the trigger verdict, the admission of a trigger, and the keeping of chatter.

    The host sets the collaborators declared below; every method reads them through ``self``.
    """

    _policy: ChannelPolicyProvider | None
    _pairing: PairingStore
    _fx: MessageEffects
    _context_buffer: GroupContextBuffer
    _tracker: GroupFollowUpTracker
    _bot_loop_guard: BotLoopGuard

    async def resolve_group_user(
        self,
        msg: InboundMessage,
    ) -> tuple[str, InboundMessage] | None:
        """Resolve user_id for group messages via GroupPolicy + trigger check.

        Returns (user_id, possibly-modified msg) or None to skip.
        Flow: groupPolicy → enabled_groups → trigger check → context buffer → default_user_id.
        The admission gates (control-plane forward, group policy, enabled groups, guest mention) are mirrored
        side-effect-free in ``sender_admission``; the verdict on whether the message starts a turn, apart from the
        BotLoopGuard count, is mirrored in ``is_group_chatter``. Change them together.
        """
        if forwarded := forwarded_identity(msg):
            return forwarded, msg

        policy = await self._get_group_policy(msg.channel)

        if policy == GroupPolicy.DISABLED:
            logger.warning("PolicyResolver: group disabled for %s, ignoring", msg.channel)
            return None

        enabled = await self._get_enabled_groups()
        is_guest_turn = False
        if msg.chat_id not in enabled:
            if await self._is_guest_mention_allowed(msg):
                is_guest_turn = True
            else:
                return None

        chat_id = msg.chat_id or msg.sender_id

        should_respond, cleaned = await self._should_respond_in_group(msg)

        # BotLoopGuard: bot-authored triggers that passed the sender gate are
        # capped per chat; two automation agents must not run unbounded turns.
        # Dropped messages fall through to the non-trigger path below.
        if should_respond and msg.is_bot:
            allowed, state = self._bot_loop_guard.admit(f"{msg.channel}:{chat_id}")
            if not allowed:
                logger.warning(
                    "PolicyResolver: BotLoopGuard %s, dropping bot trigger in %s:%s",
                    state,
                    msg.channel,
                    chat_id,
                )
                should_respond = False

        from app.channels.routing.channel_data_plane import ChannelDataPlaneService

        if not should_respond:
            self.record_group_chatter(msg)
            return None

        # Stamped with the time the trigger is decided; the row is written after the verdict, below.
        decided_at = datetime.now(timezone.utc)
        try:
            return await self._admit_group_trigger(msg, cleaned, chat_id, is_guest_turn)
        finally:
            # In every outcome, after the verdict, so the identity gate's quota check counts earlier rows only.
            # Group rows carry no authenticated identity, so they are never learnable.
            is_command = cleaned == "___MUTE_CONFIRMED___" or is_exempt_diagnostic_command(cleaned)
            asyncio.create_task(
                ChannelDataPlaneService.record_inbound(
                    msg,
                    is_trigger=True,
                    is_command=is_command,
                    received_at=decided_at,
                )
            )

    async def _admit_group_trigger(
        self,
        msg: InboundMessage,
        cleaned: str,
        chat_id: str,
        is_guest_turn: bool,
    ) -> tuple[str, InboundMessage] | None:
        """Resolve the sender of a group trigger: the context buffer is drained into it, then identity and quota decide."""
        # Clean thread-mute message from processing to prevent agent triggering on confirmations
        if cleaned == "___MUTE_CONFIRMED___":
            return None

        if cleaned != msg.content:
            msg = dataclasses.replace(msg, content=cleaned)

        context = await self._context_buffer.drain_async(msg.channel, chat_id)
        if context:
            msg = dataclasses.replace(msg, context_messages=context)

        if self._policy:
            default_uid = await self._policy.get_default_user_id()
            if default_uid:
                if is_guest_turn:
                    guest_meta = dict(msg.metadata or {})
                    guest_meta[METADATA_GUEST_TURN_KEY] = "1"
                    if msg.thread_id:
                        self._tracker.activate(f"{msg.channel}:{msg.chat_id}:{msg.thread_id}")
                    return f"guest_{msg.channel}_{msg.sender_id}", dataclasses.replace(msg, metadata=guest_meta)
                return await resolve_group_sender_identity(self._pairing, self._fx, msg, default_uid, self._tracker)

        return None

    async def is_group_chatter(self, msg: InboundMessage) -> bool:
        """Whether a group message would start no turn, for a caller that would queue it behind a running one.

        Applies to a chat the group gates of ``resolve_group_user`` admit: a control-plane forward and a chat the policy
        refuses keep the normal path. The trigger verdict is taken without muting a thread or telling the chat, which
        the turn that handles a message does.
        """
        if forwarded_identity(msg):
            return False
        if (
            await self._get_group_policy(msg.channel) == GroupPolicy.DISABLED
            or msg.chat_id not in await self._get_enabled_groups()
        ):
            return False
        should_respond, _ = await should_respond_in_group_support(self._policy, self._tracker, self._fx, msg, commit=False)
        return not should_respond

    def record_group_chatter(self, msg: InboundMessage) -> None:
        """Keep a group message that starts no turn: the ledger records it, a person's text becomes context of the next turn."""
        from app.channels.routing.channel_data_plane import ChannelDataPlaneService

        # The row id and the receipt time are fixed here, so the buffered copy and its ledger row are one message.
        received_at = datetime.now(timezone.utc)
        message_id = msg.message_id or f"msg_{uuid.uuid4().hex[:16]}"
        asyncio.create_task(
            ChannelDataPlaneService.record_inbound(
                dataclasses.replace(msg, message_id=message_id), is_trigger=False, received_at=received_at
            )
        )
        # Buffer human chatter only: bot/alert noise crowds out human context and can seed bot-to-bot loops.
        # The ledger read leaves the same senders out, so the buffered copy skips them too.
        # Persistence above stays unconditional for DWD completeness. The buffered text reaches a later turn's
        # prompt exactly like the ledger rows do, so it is masked the same way before it is kept.
        if msg.is_bot or (msg.sender_name and is_alert_or_bot_sender(msg.sender_name)):
            return
        self._context_buffer.append(
            msg.channel,
            msg.chat_id or msg.sender_id,
            ContextEntry(
                sender_id=msg.sender_id,
                content=redact_sensitive_text(msg.content),
                timestamp=received_at.timestamp(),
                sender_name=msg.sender_name,
            ),
            message_id,
        )

    async def _should_respond_in_group(self, msg: InboundMessage) -> tuple[bool, str]:
        """Determine whether the bot should respond based on trigger config."""
        return await should_respond_in_group_support(self._policy, self._tracker, self._fx, msg)

    async def _get_group_policy(self, channel: str) -> GroupPolicy:
        return await query_group_policy(self._policy, channel)

    async def _get_enabled_groups(self) -> set[str]:
        return await query_enabled_groups(self._policy)

    async def _is_guest_mention_allowed(self, msg: InboundMessage) -> bool:
        return await check_guest_mention_allowed(self._policy, msg)
