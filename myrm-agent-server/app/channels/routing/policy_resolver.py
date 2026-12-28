"""Policy resolution for inbound messages.

Resolves the sender's system user_id by checking DM/group policies,
pairing status, and WhatsApp LID fallback logic.

[INPUT]
- channels.protocols.pairing::PairingStore, ChannelPolicyProvider, DmPolicy, PairingStatus (POS: identity binding and policy protocols)
- channels.routing.bot_loop_guard::BotLoopGuard (POS: bot-to-bot reply loop protection: caps admitted bot triggers per conversation)
- channels.routing.context_buffer::GroupContextBuffer (POS: group chat context accumulation buffer)
- channels.routing.message_effects::MessageEffects (POS: typing/reaction/placeholder side effects)
- channels.routing.policy_resolver_group::GroupIngressMixin (POS: the group half of the resolver: group trigger verdict, admission and chatter)
- channels.routing.policy_resolver_support::BoundedCooldownMap, GroupFollowUpTracker, policy query and sender check helpers (POS: policy lookups, cooldown and follow-up tracking, the owner rule)
- channels.routing.sender_admission::check_sender_admitted, is_untrusted_event_sender (POS: side-effect-free admission and sender-trust checks)
- channels.types::InboundMessage (POS: core message type shared by every channel)

[OUTPUT]
- PolicyResolver: InboundMessage → user_id resolution (or None to skip), plus the read-only is_sender_admitted / is_untrusted_event_sender
- The group half (``resolve_group_user``, ``is_group_chatter``, ``record_group_chatter``) is inherited from ``GroupIngressMixin``

[POS]
Inbound policy resolution: decides whether a message reaches an agent turn and under which identity.
Handles DM/group policy evaluation, user identity resolution, and pairing state management.
Router holds an instance via composition and calls resolve_group_user / resolve_dm_user,
and is_sender_admitted / is_untrusted_event_sender for work that runs before those resolvers but must follow the
access policy and the sender's trust level: event-triggered jobs and the processing of a turn's attachments.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Callable

from app.channels.protocols.pairing import (
    ChannelPolicyProvider,
    DmPolicy,
    PairingStatus,
    PairingStore,
)
from app.channels.routing.bot_loop_guard import BotLoopGuard
from app.channels.routing.context_buffer import GroupContextBuffer
from app.channels.routing.message_effects import MessageEffects
from app.channels.routing.policy_resolver_group import GroupIngressMixin
from app.channels.routing.policy_resolver_support import (
    BoundedCooldownMap,
    GroupFollowUpTracker,
    check_sender_daily_quota,
    forwarded_identity,
    is_exempt_diagnostic_command,
    query_dm_policy,
    resolve_paired_user,
)
from app.channels.routing.sender_admission import check_sender_admitted, is_untrusted_event_sender
from app.channels.types import InboundMessage

logger = logging.getLogger(__name__)

ChannelLookup = Callable[[str], object | None]


class PolicyResolver(GroupIngressMixin):
    """Resolves sender identity via DM/group policy and pairing store.

    Stateless with respect to messages — all mutable state (context buffer)
    is injected from the Router.
    """

    def __init__(
        self,
        pairing: PairingStore,
        policy: ChannelPolicyProvider | None,
        context_buffer: GroupContextBuffer,
        fx: MessageEffects,
        get_channel: ChannelLookup,
    ) -> None:
        self._pairing = pairing
        self._policy = policy
        self._context_buffer = context_buffer
        self._fx = fx
        self._get_channel = get_channel
        self._cooldown = BoundedCooldownMap()
        # Thread-Aware active multiround follower-up tracker
        self._tracker = GroupFollowUpTracker(ttl_seconds=600.0, max_size=1000)
        # Bot-authored trigger loop protection (per-conversation sliding window)
        self._bot_loop_guard = BotLoopGuard()

    @property
    def pairing(self) -> PairingStore:
        """Expose pairing store for router commands."""
        return self._pairing

    async def is_sender_admitted(self, msg: InboundMessage) -> bool:
        """Whether the access policy lets this sender through, decided without any side effect.

        For work that must follow the policy but runs before ``resolve_*_user``, which reply, count and pair.
        """
        return await check_sender_admitted(self._pairing, self._policy, self._get_channel, msg)

    async def is_untrusted_event_sender(self, msg: InboundMessage) -> bool:
        """Whether the sender is anyone but the owner, by the rule that fences a chat turn from that sender.

        Decided without any side effect, for work that runs before ``resolve_*_user`` but must be fenced like
        the chat turn those resolvers would start.
        """
        return await is_untrusted_event_sender(self._pairing, msg)

    async def resolve_dm_user(self, msg: InboundMessage) -> str | None:
        """Resolve the sender's system user_id via DM policy + PairingStore.

        The admission gates (control-plane forward, DM policy, ACTIVE pairing incl. the LID mapping) are mirrored
        side-effect-free in ``sender_admission``; change them together. A carried identity counts only through
        ``forwarded_identity``.
        """
        if forwarded := forwarded_identity(msg):
            return forwarded

        # BotLoopGuard applies to DMs too: an automation bot relaying into DM
        # must not run unbounded agent turns. Human DMs are never counted.
        if msg.is_bot:
            allowed, state = self._bot_loop_guard.admit(f"{msg.channel}:{msg.chat_id or msg.sender_id}")
            if not allowed:
                logger.warning(
                    "PolicyResolver: BotLoopGuard %s, dropping bot DM in %s:%s",
                    state,
                    msg.channel,
                    msg.sender_id,
                )
                return None

        policy = await self._get_dm_policy(msg.channel)

        if policy == DmPolicy.DISABLED:
            logger.warning("PolicyResolver: DM disabled for %s, ignoring", msg.channel)
            return None

        user_id: str | None = None
        if policy == DmPolicy.OPEN:
            user_id = await self._resolve_paired_user(msg)
            if not user_id:
                # Security Gate: Prevent silent privilege escalation to default_user_id (e.g. sandbox/admin).
                guest_uid = f"guest_{msg.channel}_{msg.sender_id}"
                logger.info(
                    "PolicyResolver: Unpaired sender %s/%s assigned guest %s",
                    msg.channel,
                    msg.sender_id,
                    guest_uid,
                )
                user_id = guest_uid
        elif policy == DmPolicy.PAIRING:
            user_id = await self._resolve_with_pairing(msg)
        else:
            user_id = await self._resolve_allowlist(msg)

        if user_id and user_id.startswith("paired_member_"):
            if not is_exempt_diagnostic_command(msg.content):
                is_exceeded, daily_quota, usage_count = await check_sender_daily_quota(self._pairing, msg)
                if is_exceeded:
                    logger.warning(
                        "PolicyResolver: sender %s/%s exceeded daily quota %d (used %d)",
                        msg.channel,
                        msg.sender_id,
                        daily_quota,
                        usage_count,
                    )
                    await self._fx.send_quota_exceeded_reply(msg, daily_quota)
                    return None

        if user_id and msg.sender_name:
            await self._touch_display_name(msg)

        if user_id:
            from app.channels.routing.channel_data_plane import ChannelDataPlaneService

            is_auth = not user_id.startswith("guest_") and not user_id.startswith("paired_member_")
            msg_with_user = dataclasses.replace(msg, user_id=user_id)
            asyncio.create_task(
                ChannelDataPlaneService.record_inbound(
                    msg_with_user,
                    is_trigger=True,
                    is_command=is_exempt_diagnostic_command(msg.content),
                    is_authenticated=is_auth,
                )
            )

        return user_id

    async def _touch_display_name(self, msg: InboundMessage) -> None:
        """Best-effort update of display_name when the sender's name changes."""
        try:
            await self._pairing.touch_display_name(msg.channel, msg.sender_id, msg.sender_name or "")
        except Exception:
            logger.debug(
                "touch_display_name failed for %s/%s",
                msg.channel,
                msg.sender_id,
                exc_info=True,
            )

    async def _get_dm_policy(self, channel: str) -> DmPolicy:
        return await query_dm_policy(self._policy, channel)

    async def _resolve_allowlist(self, msg: InboundMessage) -> str | None:
        """Allowlist mode: only ACTIVE pairings are processed, others silently ignored."""
        user_id = await self._resolve_paired_user(msg)
        if user_id:
            return user_id

        status = await self._pairing.get_status(msg.channel, msg.sender_id)
        if status == PairingStatus.BLOCKED:
            logger.warning("PolicyResolver: blocked %s/%s", msg.channel, msg.sender_id)
            return None

        logger.warning(
            "PolicyResolver: unpaired %s/%s (allowlist mode)",
            msg.channel,
            msg.sender_id,
        )
        return None

    async def _resolve_paired_user(self, msg: InboundMessage) -> str | None:
        """The sender's identity from an ACTIVE pairing, also via the verified WhatsApp LID mapping."""
        return await resolve_paired_user(self._pairing, self._get_channel, msg)

    async def _resolve_with_pairing(self, msg: InboundMessage) -> str | None:
        """Pairing mode: auto-create PENDING for unknown senders."""
        user_id = await self._resolve_paired_user(msg)
        if user_id:
            return user_id

        status = await self._pairing.get_status(msg.channel, msg.sender_id)
        if status == PairingStatus.BLOCKED:
            logger.warning("PolicyResolver: blocked %s/%s", msg.channel, msg.sender_id)
            return None

        if status == PairingStatus.PENDING:
            await self._rate_limited_pending_reply(msg)
            return None

        default_uid = ""
        if self._policy:
            default_uid = await self._policy.get_default_user_id() or ""
        await self._pairing.bind(
            msg.channel,
            msg.sender_id,
            default_uid,
            status=PairingStatus.PENDING,
            display_name=msg.sender_name,
        )
        logger.warning("PolicyResolver: auto-paired %s/%s as PENDING", msg.channel, msg.sender_id)
        await self._fx.send_pairing_request_reply(msg)
        self._cooldown.should_suppress(f"{msg.channel}:{msg.sender_id}")
        return None

    async def _rate_limited_pending_reply(self, msg: InboundMessage) -> None:
        """Send pending reply at most once per _PENDING_REPLY_COOLDOWN per sender."""
        key = f"{msg.channel}:{msg.sender_id}"
        if not self._cooldown.should_suppress(key):
            await self._fx.send_pending_reply(msg)
