# routing/

## Overview
Inbound message processing pipeline: routing, commands, policy, sessions.

## Emoji Reaction Approval

Reaction-capable channels — Slack, Telegram, WhatsApp, Discord, Signal, Feishu,
iMessage, **Mattermost**, **Matrix** — convert inbound emoji reactions into
`InboundMessage(metadata={"reaction": True, "target_message_id": ...})`.

> **Invariant.** Every reaction inbound is built with `mentioned=True` so it
> survives `BaseChannel._emit_inbound`'s default `SELECTIVE_POLICY`
> (`group=MENTION_ONLY`). Reactions are precise, user-driven gestures aimed at
> a specific bot message, not group-chat noise — gating them on `@mention`
> would silently drop every group-chat approval. Pinned by
> `tests/channels/test_reaction_inbound_policy.py::TestReactionConstructionSiteContract`.

`parse_approval_command` (commands/parsers.py) recognises a unified, three-tier
approval alphabet (skin-tone modifiers and Unicode variation selectors are
normalised away by `normalize_approval_emoji`):

| Decision        | Emojis                                         | Text aliases                                |
|-----------------|------------------------------------------------|---------------------------------------------|
| `allow_once`    | 👍, ❤, ✅, 🤝, 💪                              | `/approve`, `1`, `y`/`yes`, `ok`, 同意, 好的 |
| `allow_always`  | ♾️, ⭐                                         | `/approve-always`, `/always`, `aa`, `!y`, 永远允许 |
| `deny`          | 👎, ❌, 🚫                                      | `/deny`, `/deny <reason>`, `2`, `n`/`no`, 拒绝, 不行 |

Platforms whose reaction vocabulary lacks a glyph cannot express that tier by reaction: iMessage
(six tapbacks) and Feishu (official list has no ♾️/⭐ type) reach `allow_always` only through the
text aliases.

`_is_reaction_approval_valid` in `commands/router_commands/approval.py` gates a reaction with two checks:
1. **Pending-approval check** — the chat must have an open request in `_pending_approvals`.
2. **Target match** — when the reaction carries `target_message_id`, it must
   equal the open request's approval card id (`PendingApprovals.card_message_id`).

### Who may answer

One rule, `may_decide(msg, asked)` (`commands/router_commands/approval_policy.py`), serves every way of answering — a
typed word, a reaction, a button click — so the three cannot disagree. It judges the answer against the chat's open request
(`asked`, a `PendingApproval`), whose message says who asked:

- in a **DM**, whoever writes decides (the chat is one person's);
- in a **group**, only the member who asked: the sender must be named and equal the request's
  `message.sender_id`. A message that names no sender, or a request whose asker is unknown, leaves nobody
  who qualifies.

The chat counts as a group when the request or the answer says so, because a flag is only evidence when it says
group. A channel that cannot tell reports a direct chat, so the message that answers a request asked in a group
must not turn that group into a DM. A button click's chat kind depends on the channel: Telegram takes it from the
chat of the message the button sits on; a Feishu card callback, which names its chat but not its kind, takes it from
the group chats that chat's typed messages were seen in (`providers/feishu/group_chats.py`, a bounded memory; a chat it
does not hold, never seen or evicted, counts as direct); Slack takes it from the conversation id (every payload
carries one; only a direct message's starts with `D`, and a payload that names none counts as a group), the same
for a typed message, a reaction and a click; a Teams card click reports the `isGroup` of its conversation as a typed
message does; LINE reports `is_group` but is not a mention. A click reported as a group is a group message like a
typed one, sharing the group's session and admission policy and, except LINE's, counting as addressing the bot
(`mentioned`), so a request it started is a group request that another member's click cannot take. The answer is not
judged against the chat's registry entry (`_ActiveTask.requester_id`): a delegated run asks while another member's
turn can hold it.

The question is asked at the moment the request is taken. `_handle_approval_command` asks it after the last
`await` of the handler (the risk screening of a `/deny <reason>`) and directly before `PendingApprovals.pop`.
The button handler reads the request before it authorises and, after its last `await`, resumes the run only if
`PendingApprovals.get` still returns that very request. So the request judged is the request taken: one that
ended or was replaced in between is left alone. An answer the rule refuses is still claimed by
`_claim_approval_input` (it never reaches the agent as chat text): it is logged at INFO and dropped without a
reply, and the request stays open for the asker. A bare word such as `ok` or `1` from anyone else is therefore
swallowed while an approval is pending in a group.

`_handle_approval_command` then converts the three-tier decision into the
exact payload `myrm-agent-harness.apply_approval_decisions` expects:

- `allow_once`   → `{"type": "approve"}`
- `allow_always` → `{"type": "approve", "extensions": {"allowAlways": True}}`
  — drives `add_to_allowlist_if_needed` once the channel agent executor has
  bound the user via `set_approval_user_id`; only a direct chat's answer keeps it
  (see *What a group's answer saves*).
- `deny`         → `{"type": "reject", "feedback": "Denied via {channel} channel command"}`
  — when the user provides a reason via `/deny <reason>` (capped at 280 chars),
  an additional `"guidance": "<reason>"` field is included; the harness injects
  it as a `HumanMessage` for the agent to course-correct. The IM status message
  also displays the reason (i18n key `approval_denial_with_reason_processing`).
  Without a reason, `guidance` is omitted and only the generic feedback is sent.

### What a group's answer saves

A standing approval (`allow_always`) is saved under the answering member's account, not the chat's, and every later
request of that account rides it, in this group and outside it. A group is a mixed-trust surface (other members'
messages reach the agent as context), so only a direct chat may save one. When `is_group_chat(msg, asked)` holds,
`without_standing_grant` turns every `allow_always` of the answer (a typed word, a reaction, an item of a batch)
into `allow_once`: the request is approved once and the chat says nothing was saved (`approval_always_group_note`:
on the card, else as a reply), and the downgrade is logged at WARNING. The chat-kind rule above decides it: a
request asked in a group stays a group request when its answer reaches the router flagged as a DM. A button carries
no standing approval (approve and deny only). The reaction hint on the approval prompt follows the same rule: a
direct chat's hint offers all three tiers (`approval_reaction_hint`), a group's leaves out ♾️
(`approval_reaction_hint_group`); both are catalog messages in the chat's language.

## ActionButton Callback Approval

Approval requests reach IM chats as `ActionButton`s whose `action_id` is
`approval:{approve|deny}:{record_id}`. Two senders produce them:

- `ApprovalRegistry.create_approval()` posts the same card into the chat the
  request belongs to (`chat.source != "web"`), except for held replies (`outbound_draft`):
  only the owner decides those and the owner gets the dispatcher's card.
- The notification dispatcher's owner card (`core/notifications/approval_card.py`)
  attaches buttons only for `APPROVAL_CLICK_CHANNELS` (Telegram) and only when the send
  stays local: control-plane egress (cloud sandbox) carries plain text, so a hosted Telegram
  card gets the hint too. Every other route gets a localized "open the app" hint, since a click
  there never reaches this handler.

Telegram's inbound parser is the only one that turns a click into
`InboundMessage(content="approval:approve:{id}", metadata={"callback_prefix": "act",
"origin_message_id": ...})`. No other provider sets `callback_prefix`, so clicks
on other channels never reach the guard below.

`_claim_approval_input` (`pipeline/inbound.py`, the first step of `_dispatch_inbound_message`) intercepts this **before** `parse_approval_command`
(which only handles text/emoji input) with a dedicated guard:

```python
if msg.metadata.get("callback_prefix") == "act" and msg.content.startswith("approval:"):
    asyncio.create_task(self._handle_action_button_approval(msg))
```

`_handle_action_button_approval` in `commands/router_commands/approval.py` then:

1. **Parses** action (`approve`/`deny`) and `approval_id` from content.
2. **Authorises**. An approval that is already settled has no decision left, so it is not
   authorised at all: its card is edited to the localized `approval_already_resolved` line for
   whoever clicks, and the handler exits. For a pending one:
   - a held reply (`action_type == "outbound_draft"`) may only be decided by the
     owner (`_check_admin_permission`, see *Owner Check*); anyone else gets the
     localized `approval_requires_admin` reply and the record stays pending;
   - every other approval follows *Who may answer* against the chat's open request in
     `_pending_approvals`. When the chat holds none (the approval was asked elsewhere, e.g. on
     the web, or is an external agent's permission request), nobody is known to have asked it and
     only the owner decides (`_check_admin_permission`), in a group and in a DM alike. A refused
     click is dropped without a reply (INFO log) and the record stays pending.
3. **Resolves** via `ApprovalRegistry.resolve_approval()` — only PENDING
   records are updated; one that was settled between step 2 and here (duplicate click, TTL
   sweep) gets the same card edit and the handler exits (prevents status flip on duplicate
   button clicks).
4. **Edits** the original IM message to the localized status line
   (`approval_resolved_approved` / `approval_resolved_denied` only for real `APPROVED` / `REJECTED` record statuses;
   expired or withdrawn task approvals show `approval_already_resolved`, e.g. "Approved by
   @user") so stale buttons stop inviting clicks.
5. **Routes by type** — a held reply (`action_type == "outbound_draft"`) ends at
   step 4: `resolve_approval` has already sent or released it (see *Held Replies*),
   and no LangGraph resume is needed. Otherwise, **resumes** the interrupted
   LangGraph agent via `SessionGate.submit()` with a `resume_value`
   payload and ends the chat's open request, unless that request is no longer the one
   step 2 judged (it was answered another way or replaced meanwhile, so nothing is resumed);
   or publishes `APPROVAL_RESOLVED` event if no active task
   exists in the router (e.g. WebUI concurrent resolve).

## Owner Check

`is_admin_sender(pairing, msg)` (policy_resolver_support.py) is the single rule
for "is this the sandbox owner": a control-plane-forwarded message
(`metadata["trusted_inbound"] == "control_plane"`) or a sender whose active
pairing role is ADMIN. A DM sender is not automatically the owner — an open DM
policy admits any account.

`AgentRouter._check_admin_permission` wraps it and fails closed (a lookup error
denies, because an error would end the dispatch before the session gate and drop the message). It gates:

- built-in system commands (`CommandDef.owner_only`), in DMs and groups alike.
  Commands are dispatched before `PolicyResolver`, before any identity or fence
  exists, and they act on the owner's sandbox (memory, kanban, topic bindings,
  background runs), so a system command is owner-only unless it opts in with
  `any_sender=True`. The opt-in set is the commands confined to the sender's own
  conversation that cost at most one turn: `/stop /new /compact /retry /undo
  /personality /steer /queue /status /quota /help` (in a group `/steer` is further limited to the person whose message
  started the run: it injects into a run that executes as that person). Skill and agent commands are
  never owner-only: they go through the per-turn pipeline, which resolves identity
  and applies the untrusted-ingress fence. `/help` lists only what the sender may run;
- mobile task delegation and in-flight steering of a delegated run (and `/stop` of one, which only reaches tasks the sender started from this chat; the sender is `msg.user_id or msg.sender_id`, so channels that supply no `user_id` behave like those that do): both execute
  outside the per-turn pipeline, so anyone else's message continues as an ordinary
  turn;
- decisions on held replies: the button path above, and `/draft` (an owner-only system command).

The check sees the raw `msg.sender_id`.

## Event-Trigger Admission

A cron event trigger starts an unattended job on the owner's account, so it follows the same sender policy and the same
tool fence as a chat turn from that sender. The resolvers that enforce them (`resolve_dm_user`, `resolve_group_user`)
run after the trigger hook and have side effects (inbound ledger, context buffer, pending pairings, LID binding, quota
replies, loop-guard budget), so the router first asks `PolicyResolver` two read-only questions
(`sender_admission.py`, both change nothing): `is_sender_admitted` (mirrors the admission rules: may this sender start
a job) and `is_untrusted_event_sender` (is this sender anyone but the owner). `AgentRouter._is_sender_admitted` and
`_is_untrusted_event_sender` fail closed (a lookup error skips the trigger, respectively fences the job, and logs a
warning, because an error would end the dispatch before the session gate and drop the message).

The same `is_sender_admitted` verdict decides whether a turn's attachments are worth processing:
`RouterTurnMixin._enrich_attachments` (`pipeline/turn.py`) skips speech-to-text, image download, document parsing and
sticker vision for a refused sender, so a stranger's voice note, or a photo posted in a group that is not enabled,
costs nothing and the resolvers answer the message as before. This check fails open (a lookup error processes the
attachments and logs a warning): skipping would hand an admitted sender's voice message to the agent empty.

- Admitted: control-plane forwards (they carry an identity the control plane already resolved,
  `api/channels/channel_ingress.py`, marked `trusted_inbound: control_plane`), the owner, DM senders the DM policy lets
  in (OPEN, or an ACTIVE pairing — a WhatsApp LID counts through its verified phone mapping, without being bound), and
  group messages from enabled groups or from guests when guest mention mode allows them. A carried identity counts only
  through `forwarded_identity` (`policy_resolver_support.py`: a non-empty `user_id` on a control-plane forward), which the
  resolvers and this verdict all use: without the control-plane mark it admits no one, in a DM as in a group, and
  `resolve_dm_user` ignores it. Who a sender is comes from the DM policy and the sender's pairing, so no adapter can
  name its own senders.
- Dropped: whatever the resolvers would ignore — strangers under ALLOWLIST/PAIRING, blocked or pending pairings,
  DISABLED policies, messages from groups that are not enabled.
- Group admission is per chat, not per mention: an unaddressed message in an enabled group still fires a trigger, so a
  group can be watched quietly while the bot only answers when mentioned.
- Not applied, on purpose: the member quota and `BotLoopGuard`; both cap chat turns, not trigger matching.
- Not checked: `POST /cron/trigger/event` under the API prefix (`api/cron/routes/triggers.py`), an authenticated REST
  call that carries no sender.
- Fenced, for anyone but the owner: a job the trigger starts for a paired member, a guest or any sender without an
  ACTIVE admin pairing runs under the tool fence of an untrusted chat turn. Only an ACTIVE admin pairing resolves to the
  owner's identity, so that is the pairing `is_untrusted_event_sender` looks for; a control-plane forward passes the
  admin check whatever identity it carries, so the identity it arrives with is tested as well (`is_untrusted_sender`).
  `inbound_event_dispatch.py` opens the harness `untrusted_ingress_scope()` around `CronScheduler.dispatch_event`; the
  job tasks the scheduler spawns inherit it, and `core/cron/adapters/agent_runner/runner.py` reads it. For such a run the
  read-only research lease is forced (`research_lease.py`), memory is off, the job is never queued as a goal in a chat
  and the MAIN chat history is not loaded, and workflow-template jobs are skipped. The matched message text is still
  appended to the job prompt after the injection scan; for a non-owner sender the lease bounds what it can steer.
- Not fenced: the owner's own messages, and the other trigger sources (schedule, manual run, REST, webhook, system
  event).

The same verdict answers a channel that needs to know whether a sender is admitted before a message exists
(`BaseChannel.is_sender_admitted`, used by the Discord `/voice` command and by the Discord voice listener before it
transcribes an utterance): `AgentRouter.__init__` registers
`_is_sender_admitted` on the bus (`MessageBus.set_sender_gate`) and the bus hands each registered channel a callback
that asks it. A channel nothing is registered for admits no one.
An action that acts on the owner's session rather than on the sender's own conversation also asks whether the sender is
the owner (`BaseChannel.is_sender_owner`, used by the Discord `/voice` join and leave): `AgentRouter.__init__` registers
`_check_admin_permission`, the check owner-only commands use (an ACTIVE ADMIN pairing or a control-plane forward; an
error denies), through `MessageBus.set_owner_gate`.
`tests/channels/routing/test_router_sender_gate.py` pins both registrations and the fail-closed wrappers.

The verdict and the resolvers read the same LID-to-phone mapping (`lid_mapped_phone` in `policy_resolver_support.py`);
only the resolvers go on to bind it. `tests/channels/routing/test_sender_admission.py` runs both verdicts and the real
resolvers over the same matrix of DM policy, pairing status, group state and guest mention: admission is compared with
whether the resolver lets the sender in, and trust with whether the identity the resolver gives the chat turn is fenced
by `is_untrusted_sender`, so a rule changed on one side only fails there.

## Held Replies (`reply_mode=draft_review`)

`TopicContext.holds_reply_for_review` is the single predicate for every stage
that could expose a reply before a human approved it. While it holds,
`_consume_executor_stream(hold_reply=True)` never edits streamed text into the
placeholder (progress updates still show) — resumed turns included, which is why
the flag is separate from the `topic_context` the executor receives (a resumed run gets it only when its agent is the asking turn's) — and `_deliver_agent_result` turns the
final reply into an `outbound_draft` approval; nothing is sent until the owner approves it.

The sender is left with the placeholder edited to `draft_review_pending`; its id is stored
in the draft (`payload.placeholder_id`). Whoever decides on the draft — WebUI, the button
path above, batch approve or the TTL sweeper — goes through `ApprovalRegistry`, which calls
`services/approvals/outbound_draft.py::finalize_outbound_draft`: it sends the approved
reply or releases the rejected/expired one, closes that placeholder (the same edit-then-delete
cleanup the router uses, `MessageEffects.cleanup_placeholder`), and tells the owner when an
approved reply could not go out. The router itself never sends or releases a held reply.

Where the owner's review request carries no buttons (every channel but Telegram), it ends with the commands
that decide it from chat: `/draft approve <code>` and `/draft reject <code>`
(`commands/router_commands/draft.py`). The code is the first 8 characters of the approval id
(`outbound_draft.draft_code`); a command accepts 6 or more hex characters.
`ApprovalRegistry.find_pending_outbound_drafts` resolves it among pending held replies only, so a draft code
can never decide any other approval, and a code that fits two replies decides neither. The decision then goes
through the same `resolve_approval` funnel as every other door.

## `/new` Session Boundary Cleanup

`_handle_new_session` in `commands/router_commands/session.py` performs a three-phase cleanup
before opening the new conversation:

1. **Abort running task** — `_abort_session_task(state_key, …)` cancels
   `cancel_token`, the `asyncio.Task`, cleans up the placeholder and ends the session's open
   approval request in `_pending_approvals` together with its timeout timer. This is the same
   helper used by `/stop`.
2. **Flush pending queue** — `SessionGate.clear_pending_for_key(state_key)`
   drops all queued inbound messages to prevent them from bleeding into the
   new session.
3. **Reset per-session flags** — YOLO mode (`_session_yolo`) and personality
   overrides (`_session_personality`) are cleared so the new session starts
   with default behaviour.

Only after cleanup does `handle_new_session` (commands/session.py) open the new conversation
(`start_new_conversation` → `core/channel_bridge/command_session.py::start_conversation`) and send the confirmation reply.
The conversation is stored before the reply, under a key no reset policy derives (`…:e=s<UTC stamp>`,
`channels/types/session.py::started_session_key`), so every message the sender sends once they have the confirmation,
however soon, and every command among them (`/undo`, `/retry`, `/compact`, `/handoff`, `/goal`, `/subgoal`) resolve
through the same `resolve_session_key` to it: the router keeps no "new conversation pending" state. A chat whose conversation holds no
message yet is already a clean start, so nothing is opened. When opening fails, the sender gets the `new_session_failed`
reply instead of the confirmation, because they would otherwise believe they have a clean start they do not have.

A forwarder that answered `/new` itself sets `force_new_epoch` (`METADATA_NEW_CONVERSATION_KEY`; the channel ingress
takes it) on the sender's next message. `_open_requested_conversation` (`pipeline/inbound.py`) spends the flag on the
consume loop right after the locale is known and before any approval, command or gate step reads the message: it opens
the conversation and strips the flag, so no later step, journal replay or resumed turn sees it. When opening fails the
sender is told and the message is dropped, since answering it in the conversation they left is what they asked not to
happen.

## Consume-Loop Resilience

`_consume_loop` (`pipeline/lifecycle.py`) consumes the inbound queue and hands each message to
`_dispatch_inbound_message` (`pipeline/inbound.py`), which routes one message. Two invariants keep
inbound routing available:

- **Per-message isolation** — the loop wraps each dispatch in `try/except Exception`
  and logs at ERROR (with the channel and message id) before continuing, so one
  poisoned message (a handler or an awaited I/O failure) cannot end the loop and
  silence every channel. `CancelledError` is re-raised: it is shutdown, not a
  message failure.
- **Crash visibility and self-heal** — the loop task is created through
  `app.core.infra.background_task.spawn_observed_task(name="agent_router_consume")`,
  so a task that does end (held by a strong reference, it would otherwise die
  silently) leaves a stack-trace ERROR. `ChannelGateway._health_loop` then sees the
  finished task (`AgentRouter.is_consume_loop_alive`) and restarts it with
  exponential backoff, so a deterministic startup crash cannot spin.

## Shutdown and the Inbound Journal

`AgentRouter.stop` (`pipeline/lifecycle.py`) first takes every message that has not started a turn out of the gate
(`SessionGate.drain_unstarted()`: the debounce buffer and the queues behind running turns; approval answers stay out, they
belong to a run the stop ends) and writes each to the inbound journal through `_journal_inbound`; `ChannelGateway._recover_journal`
replays them at the next start. The gate is emptied before the running turns are cancelled because a cancelled turn's end
starts the next queued turn: with the queue still full, the shutdown would run a new agent turn.

The turns the stop cancels get `_SHUTDOWN_TURN_GRACE_SECONDS` (5s) to finish unwinding before the notices go out and before
anything they share is torn down: a cancelled turn still releases its database session and channel resources on the event
loop, and the shutdown goes on to close what those sessions run on. All the cancelled turns are waited for together, so the
grace is one bound, not one per turn; a turn still unwinding when it ends is logged at warning level and left behind, so a
turn that never finishes cannot hold the shutdown up.

A turn the stop cancels is not replayed: re-running a half-done turn would repeat the steps that already had effects. Its
chat is told instead: `stop` sends `turn_interrupted_by_restart` (`channels/i18n`) to the chat of every turn it cancelled,
through the same `_notify_chat` the stuck-task watchdog uses (the turn's live placeholder message becomes the notice; a turn
without one gets a new message), and `ChannelGateway.stop` drains the outbound queue before closing the channels, so the
notice is sent while they are still up. The notices go out together, and each send has `_NOTICE_SEND_TIMEOUT` (3s, shorter
than the gateway's outbound drain) to finish; a placeholder edit is a call to the channel's API with no time limit of its own,
so without the bound one unresponsive API would hold the whole shutdown up. A send that times out is logged at warning level,
a failed one at debug level; the notice is best effort.

What a stop does not park: a message that reaches the bus after the stop has begun. `ChannelGateway.stop` stops the router
first, drains the outbound queue for up to 5 seconds, and only then stops the channels (`../core/gateway.py`), so the channels
keep delivering while the router no longer consumes. The consume loop ends only near the end of `stop`; a message it takes
before that is cleared with the gate, or, when the debounce window is short, starts a turn during the shutdown; a message it
never takes is dropped when the bus stops.

What the journal replays: a turn that was running when the process died (its entry is written when the turn starts and no
`finally` ran to acknowledge it), and the messages a stop parked. A turn that ended is acknowledged and not replayed
(`pipeline/turn.py`, the `finally` of `_handle_merged`): completed, failed, ended by `/stop`, or cancelled by a stop. Entries
past their TTL (`inbound_journal.py`, 10 minutes) are dropped at recovery.

What a replay is: the message as it arrived, not its text alone. An entry holds the whole `InboundMessage` in its wire form
(`types/inbound_wire.py`), so attachments, the quoted reply, group context, thread, sender, timestamps and an approval answer's
`resume_value` come back. Two things are left out because the replayed turn derives them again: `channel_capabilities` (read
from the live channel) and the yolo window (a stale window must not outlive its restart). `restore_inbound` rebuilds the
message and marks it `is_recovery`; the turn keeps its entry instead of writing a new one (the gate merges the replays of one chat into one turn, which names every entry it stands for and acknowledges them all when it ends; a replay never shares a turn with a live message), and the agent is told on the live turn
only that the message reached the server before a restart, may already have been partly handled, and that a step with effects outside
the chat is to be checked before it is repeated (`execute_preamble/replay_notice.py`). An attachment whose local file no longer exists
keeps its url when it has one, otherwise it is dropped and named in the message text so the agent does not wait for a file that cannot arrive. An entry that cannot be
decoded is logged and skipped, the others still replay. The journal table holds one JSON payload per entry; a table of another
column set is dropped when the journal opens (entries live ten minutes, so there is nothing to migrate) and the drop is logged.

## Stuck Task Watchdog

`_janitor_loop` (`pipeline/lifecycle.py`) runs `_janitor_sweep` every `_JANITOR_INTERVAL` (60s). It is
spawned through `spawn_observed_task(name="agent_router_janitor")`, so an
unexpected end is logged with a stack instead of dying silently. A sweep
evicts expired callbacks, streaming sessions and stale session state, then
calls `_reap_stuck_tasks` to detect IM agent tasks exceeding
`_STUCK_TASK_TIMEOUT` (600s). The janitor is the only evictor of that state, so
a sweep that raises is logged at ERROR and the next cycle retries; only
cancellation ends the loop. For each stuck task:

1. **Cancel** — `cancel_token.cancel()` + `task.cancel()`.
2. **Resource cleanup** — stop typing indicators, clean up placeholder message
   with a localized timeout notification (`stuck_task_timeout_user_message`); the send is bounded by
   `_NOTICE_SEND_TIMEOUT`, so a channel API that does not answer cannot keep the watchdog from freeing the chat (step 4).
3. **State cleanup** — remove from `_active_tasks`, `_cleanups`, `_pending_approvals` (which also ends its timeout timer).
4. **SessionGate release** — `release_turn(entry.gate_key, entry.gate_turn)` frees the turn
   the task ran as (both recorded on `_ActiveTask` when the task started) and starts the next
   queued one; it is a no-op once the cancelled task has unwound and ended that turn itself, and
   it never ends a later turn.

This prevents semaphore exhaustion (max 5 concurrent tasks) and session
deadlocks when an agent execution hangs without crashing.

## Bot-Authored Ingress Guard (bot 互刷与告警噪音防护)

Co-resident bots (alert feeds, sign-in bots, other AI agents) share group
chats with humans. Unchecked, they burn LLM turns on free-response groups and
two automation agents replying to each other can loop forever. Defense in
depth:

1. **Sender gate (layer 0)** — `should_respond_in_group_support`
   (policy_resolver_support.py): a bot-authored message never triggers a turn
   unless it explicitly addresses this bot (`msg.mentioned`). Runs before
   free-response whitelist / mute / thread exemption / PREFIX-ALL layers.
2. **Implicit-mention hygiene (providers)** — reply-to-bot (Telegram) and
   thread auto-reply (Slack) grant implicit mention **only to human senders**;
   a bot replying to our message must not wake the agent. `is_bot` is
   collected on Telegram/Feishu/Discord/Slack (`bot_id`).
3. **BotLoopGuard (loop backstop)** — admitted bot triggers (explicit
   mentions, DM relays) are counted per conversation; 20 events within 300s
   trip a 600s cooldown. Built-in safety default, no config surface; humans
   are never counted nor dropped.
4. **Observed-context hygiene** — bot chatter never enters the
   `GroupContextBuffer` (memory path: `msg.is_bot`), and context retrieval
   (repo `get_recent_context`) excludes agent self rows (session transcript
   already carries them) plus bot/alert sender names (`is_alert_or_bot_sender`,
   same predicate as distillation). The persisted path also matches the memory
   path's contract: it skips messages addressed to the bot (`observed_only`,
   `is_trigger`: those that started a turn are in the transcript, and a
   turned-away sender's text, e.g. over quota or a full queue, must not reach
   another turn, and neither may a command the router answers without a turn) and hands each message out once and only while it is younger
   than `max_age` (`since` = `now - max_age`; the ids already handed out are
   kept in `GroupContextBuffer`).
5. **Anti-injection declaration** — `_format_group_context_section`
   (channel_bridge/agent_executor/helpers.py) anchors a fixed English
   statement under the context header: observed messages are not necessarily
   addressed to the agent; only the post-separator trigger line is a directed
   request.

Pinned by `tests/channels/routing/test_bot_loop_guard.py`,
`tests/channels/test_routing_policy_group_gates.py::TestBotSenderGate`,
`tests/channels/providers/telegram/test_telegram_inbound_mention.py::TestReplyToBotImplicitMention`,
`tests/channels/providers/slack/test_slack_thread_auto_reply.py::TestBotSenderThreadGate`,
`tests/channels/test_channel_data_plane.py::TestObservedContextHygiene`, and
`tests/core/channel_bridge/test_group_context_declaration.py`.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Inbound message processing pipeline: routing, commands, policy, sessions. | — |
| bot_loop_guard.py | Core | BotLoopGuard: per-conversation sliding-window budget for bot-authored triggers (20 events/300s → 600s cooldown). Caps bot-to-bot reply loops that survive the explicit-mention gate; human messages never counted. | [OK] |
| block_chunker.py | Core | `BlockChunker` / `ChunkConfig`: when a streamed preview is worth sending (`should_emit_block`) and where to cut it without splitting a code block (`find_break_point`). A fence line is "```" and a word before the newline wherever it stands (a closing fence glued to the end of a code line counts), or a line that begins with backticks and carries any info string (`c++`, `python title=demo`), so a block counts as open until its closing fence whatever the info string says. | [OK] |
| command_defs.py | Core | CommandDef data model (`any_sender` opt-in + `owner_only` property: system commands are owner-only unless confined to the sender's own conversation), CommandAction/CommandKind enums, built-in SYSTEM_COMMANDS tuple (stop, new, compact, retry, undo, yolo, personality, bind, unbind, topic, draft, goal, subgoal, steer, queue, background (aliases bg, btw), handoff, kanban, memory, learn, memo, review-week, status, quota, help). | — |
| command_registry.py | Core | CommandRegistry: central O(1) lookup for slash commands. Validates names and prevents system command overwriting. `help_lines(owner=…)` leaves owner-only commands out for other senders. | — |
| commands/（子包） | Core | 命令域子包：`parsers.py`（参数解析）、`session.py`（/new、/compact）、`topic.py`（话题命令）、`turns.py`（/retry、/undo）；`router_commands/` 聚合 `RouterCommandsMixin` 与各命令族 mixin（approval、approval_end、delegation、draft、goals、memory、modes、quota、session、stop）。`commands/__init__.py` 为聚合门面 | [OK] |
| context_buffer.py | Core | GroupContextBuffer：非触发群消息按（渠道, chat_id）累积，触发消息时排空并注入 `InboundMessage.context_messages`。每条消息以其账本行 id 标识，时间戳为 epoch 秒（与账本行同一时钟）。`drain_async` 取账本行（`since = now - max_age`），再补上缓冲中账本尚未可见的消息（写入未落盘或写入失败），按 id 去重后按时间排序；进程内每条消息只给一次，已给出的 id 记在 `_handed` 中。过期的缓冲消息与记账在排空时清理，`append` 触发的周期清扫（每个 `max_age` 一次）释放从不再排空的群。`forget(渠道, chat_id?)` 在清空账本时丢弃内存副本与记账。不取被点名的消息（`is_trigger`：起了回合的会话记录里已有，被拒的——超配额、队列满——其文字不该流入别人的回合；被路由器直接答复、不开回合的命令（`is_command`）同样不取），也不取发言人为机器人或告警的消息。 | [OK] |
| context_document.py | Core | `enrich_context_document()`: asks the message's channel (`BaseChannel.read_context_document`) for the document the turn is about and puts it in `metadata[METADATA_CONTEXT_DOCUMENT_KEY]`, body clamped to `MAX_CONTEXT_DOCUMENT_CHARS`. Called by `RouterExecutionMixin._execute_prepared_context` right before the agent stream — the journal and the data-plane ledger serialize message metadata when they snapshot it, so the body must not exist earlier; the metadata is a new dict, never an in-place edit. A provider fault leaves the message unchanged. | — |
| friendly_errors.py | Core | Member-safe error wording: `friendly_error_text(kind)` / `friendly_error_message(exc)` return one localized sentence per `ErrorKind` plus an 8-hex reference id (operators grep the logs by it); the provider's text, endpoints and diagnostic steps never reach the chat. Billing, auth and model-not-found additionally get account guidance (`error_*_owner` keys: top up, check the key, pick another model) only when the caller passes `account_guidance=True`, which the executor does for a trusted owner's direct message and never for guests, paired members or groups. `ERROR_TYPE_METADATA_KEY` / `is_error_reply` mark a reply as a failed turn (the delegation coordinator reads the marker). Shared by the router's exception path, the executor's failed-stream and exception replies, and the delegation coordinator (exception wording and the failed-turn marker). | [OK] |
| graceful_degradation.py | Core | Graceful degradation controller for smooth quality adaptation. | [OK] |
| inbound_risk_gate.py | Core | IM wrapper of the shared risk entry `screen_user_text` (`services/risk/ingress.py`): a user-typed inbound text that matches a risk rule is held, the sender gets the fixed `risk_inbound_blocked` notice (the chat for groups, the sender for DMs) and the message never reaches an agent. Used by the router's turn, delegation, in-flight delegation steering and the group text kept as context while the chat's turn runs, for every system command with arguments (`/steer`, `/background`, `/goal`, `/kanban`, …) once in `_dispatch_resolved`, and for the reason of `/deny <reason>` in `_handle_approval_command` (a held reason leaves the approval pending). | [OK] |
| message_effects.py | Core | Message side-effect operations (typing/keepalive, placeholder, reply, busy ack). Its `reactions` attribute is the `ReactionFunnel` (`reactions/funnel.py`), the one place a reaction leaves the router; the status reaction of a turn is `reactions/status.py`. `edit_placeholder` prepares the reply like any outbound (downgrade + risk gate), renders it once and hands the channel each chunk stamped as rendered (`mark_rendered`; the first chunk to `edit_placeholder_message`, the rest through the bus), the edit carries the first chunk of text and, on a channel that declares native buttons, the reply's buttons (the others got them as text from the downgrade), and attachments go out as a files-only follow-up through the bus. When the edit fails the reply goes out as a new message and the placeholder is deleted (best effort), so no "thinking" message stays behind. `edit_progress` caps the label in the channel's `length_unit`. send_quota_exceeded_reply 提供配额超限多语言提醒。`send_unread_steering_reply` 把一个自行结束的回合没读到的 `/steer` 指令（每条一行）以系统提示发回发送者。 | [OK] |
| pending_approvals.py | Core | `PendingApprovals`: the router's registry of tool approvals a chat is waiting on, keyed by router state key; one owner for the wait, the approval card id and the timeout timer (harness `ApprovalTimeoutScheduler`, claim key `channel:peer`). Whoever ends a wait (the chat's answer, `/stop`, `/new`, the stuck-task janitor, the timeout) goes through it. When the timer runs out it reports through `on_expire`; the router (`_resume_after_approval_timeout`) rewrites the card with the localized outcome and submits a resume message through the `SessionGate`, so the resumed run is an ordinary router turn that `/stop` reaches. `PendingApproval.resume_message` builds that message (same sender and identity, session-scoped metadata and the inbound-journal replay marks dropped, so the resume of a replayed asking turn is journaled and acknowledged as the live message it is, `approval_timed_out` set so the preamble does not claim the key again and `_prepare_execution_context` does not re-run admission). Each entry records the `agent_id` of the session it was asked in (`session_agent_id(topic_context)`, the topic's `effective_agent_id`); `get(state_key)` lets the router retire the entry when a new turn starts in that same agent session (`_retire_open_approval`: the card is rewritten with `approval_superseded` and its timer ends, because the new input consumes the suspended run and a late answer would not be applied), while an approval of another agent in the same chat is left open. A resumed run goes back to the session of the turn that asked, whose key carries the agent: `answer_resume_message` (a person's answer, from `/approve`, `/deny` or the approval buttons) and `PendingApproval.resume_message` (the timeout) both carry the asking message's alias route (`route_agent_id`) and agent session (`resume_agent_id`), and `resume_topic_context` hands the resumed run the resolved `topic_context` only when its agent is that session's (a delegated run stays agent-less, a chat bound to another agent since the ask is not followed). The channel session key is pinned the same way: the approval card names the asking turn's session (`ProgressUpdate.session_key`), the entry keeps it (`PendingApproval.session_key`), and both resume messages carry it as `METADATA_RESUME_SESSION_KEY`, because a key worked out when the answer arrives can sit in another reset epoch than the chat that asked; only the open request can name it, so a key a message carries itself is dropped from the resume. | [OK] |
| pipeline/（subpackage） | Core | The `AgentRouter` mixins in the order a message meets them: `lifecycle.py` (run loop, janitor, stuck-task watchdog), `inbound.py` (dedup, sender checks, routing of one message), `command_dispatch.py` (slash command to handler), `turn.py` (`_handle_merged`), `execution.py` (topic resolution, execution context, the agent run), `delivery.py` (effects, reply delivery, draft hold) and `hosts.py` (their typing protocols); see `pipeline/_ARCH.md`. | [OK] |
| placeholder_strategy.py | Core | Adaptive placeholder defer (180ms) and short-circuit for fast replies; eager materialize on stream activity. The reply is measured (`utf16_len`) before it is rendered, so a lone surrogate in it counts as the one unit it is instead of raising. | [OK] |
| policy_resolver.py | Core | Inbound policy resolution: decides whether a message reaches an agent turn and under which identity. 支持群聊发言人特权解耦 (Group Ingress Sender-Scoped RBAC & Confused Deputy Mitigation)，仲裁 Admin (沙箱所有者特权) / Member (每日触发次数配额；回合启用不可信入口栅栏) / Guest (回合启用不可信入口栅栏)。放行 /status, /quota, /help 只读自查诊断命令；这些命令与群内静音确认不开回合，入账为 `is_command` 行，不占每日配额（`get_daily_trigger_count` 排除它们）。Bot-authored 入口防护：群触发与 DM 路径均经 BotLoopGuard 限流，bot 消息不进入观察上下文缓冲。`is_sender_admitted` / `is_untrusted_event_sender` 暴露只读准入与发送者信任判定（`sender_admission.py`），供路由器在解析器之前为 cron 事件触发把关并划定工具栅栏，并让被拒绝的发送者的附件不被转写、下载或解析。群聊入口（`resolve_group_user`、`is_group_chatter`、`record_group_chatter`）由 `GroupIngressMixin`（`policy_resolver_group.py`）提供；`is_group_chatter` 对群聊消息做不禁言、不回复的触发判定；`record_group_chatter` 保存不触发回合的群聊消息（记账、成为下一回合的上下文；进缓冲前与账本一样先经 harness `redact_sensitive_text` 遮蔽凭据），`resolve_group_user` 的非触发分支与路由器对回合进行中到达的群聊纯文本（先过入站风险闸门）共用这一份记录逻辑；`tests/channels/routing/test_group_chatter_parity.py` 在同一组群策略、触发方式、线程与 bot 条件下比对 `is_group_chatter` 与 `resolve_group_user` 是否把消息记为非触发，两侧判定改一边就会失败。 | [OK] |
| policy_resolver_group.py | Core | `GroupIngressMixin`，`PolicyResolver` 的群聊半边：`resolve_group_user` 依次过群策略、启用群与 @ 访客放行，再由 `_should_respond_in_group` 判定是否点名；触发消息经 `_admit_group_trigger` 排空群上下文、解析发言人身份与每日配额，其账本行在判定之后写入（时间戳为决定时刻，配额不计入本条自身），不开回合的命令与静音确认标记 `is_command`；非触发的群聊消息由 `record_group_chatter` 入账并进入上下文缓冲；`is_group_chatter` 是同一判定的只读镜像（不禁言、不回复），供路由器排队判断。宿主（`PolicyResolver`）提供协作者，本模块不持有状态。 | [OK] |
| policy_resolver_support.py | 辅助 | BoundedCooldownMap + GroupFollowUpTracker + 群聊发言人身份仲裁与诊断命令判定 (resolve_group_sender_identity, is_exempt_diagnostic_command, should_respond_in_group_support；`commit=False` 时只判定、不执行禁言等副作用)，以及沙箱所有者的唯一判定规则 `is_admin_sender`（控制面转发或 ADMIN 配对）、携带身份的采信规则 `forwarded_identity`（只有控制面转发自带的非空 `user_id` 才被采信；解析器与准入判定共用）、DM 配对查找 `resolve_paired_user`（含 WhatsApp LID 回退绑定）与只读的 LID→手机号映射 `lid_mapped_phone`。触发判定第 0 层为 bot 发送者门控：bot 消息仅显式 mention 可触发，防告警/互刷烧 LLM；失控循环由 BotLoopGuard 兜底。 | [OK] |
| progress_estimator.py | Core | `ProgressEstimator` / `ProgressInfo`: per-reply progress hint (percentage and remaining seconds) from task-aware length heuristics (code 3x, search 2.5x, file 2x, chat 1.5x of the prompt), widened as the answer outgrows the estimate; expired sessions are swept on the TTL. | [OK] |
| reactions/（子包） | Core | Reactions: `ReactionFunnel` (the one place a reaction leaves the router: best-effort send, one warning per window for a failure that keeps happening, glyph negotiation) and the status reaction of one turn: `StatusReaction.received` starts marking the user's message beside the run (the agent does not wait for the platform), `finish(TurnOutcome)` waits for the mark, takes it off and shows the verdict once; owned by `pipeline/turn.py` alone. See `reactions/_ARCH.md`. | [OK] |
| retry_policy.py | Core | Generic retry policy component with exponential backoff, circuit breaker integration, | — |
| router.py | Core | `AgentRouter`: the inbound routing hub, composed from the `pipeline/` mixins (run loop, inbound routing, command dispatch, turn, execution), `RouterStreamMixin` and `RouterCommandsMixin`. It owns construction and the per-router state the mixins share (active tasks, cleanups, pending approvals, dedup map, session yolo/personality, SessionGate, the streaming stack), `set_inbound_journal`, `set_reaction_policy` and the `delegation_coordinator` accessor. | [OK] |
| router_constants.py | Core | Constants and pure helpers shared by routing modules. Includes silence reassurance thresholds, the time limit of a notice to a chat (`_NOTICE_SEND_TIMEOUT`), how long a stop waits for the turns it cancelled (`_SHUTDOWN_TURN_GRACE_SECONDS`) and `_is_silent_content` outbound filter. Unit tests can import directly. | — |
| router_host.py | Core | Typing protocols: host instance attributes required by the stream and command mixins (`pipeline/hosts.py` holds the protocols of the pipeline mixins). | [OK] |
| router_keys.py | Core | ``routing_state_key`` builds the key for the router's in-memory state maps (active task, /stop target, YOLO flag, pending approval, debounce queue): ``f"{channel}:{peer_id}"`` for DMs and untopiced chats, ``f"{channel}:{peer_id}:{thread}"`` for a forum topic. The topic is required because a supergroup topic binds its own agent (``SqlTopicManager`` keys bindings by ``(chat_id, thread_id)``), so a key without it let two topics overwrite each other's turn. Conversation history uses ``app.channels.types.session.SessionKey`` instead, which carries channel, peer, thread and agent for ``Chat.channel_session_key`` — the two keys answer different questions and are not interchangeable. ``routing_session_key`` keeps the chat-wide key for cross-topic chat lookups. | [OK] |
| router_models.py | Core | Data models referenced by AgentRouter in router.py, pipeline/ and commands/ (_ActiveTask with steering_token, `requester_id` for who may `/steer` a group run, `locale` for stuck watchdog i18n, `gate_key` + `gate_turn` for the watchdog's gate release, ReactionPolicy, etc.) | — |
| router_reassurance.py | Core | `run_reassurance_loop`: edit-in-place heartbeat for long-task silence detection (sends once, then edits the same message with elapsed time and stage; a failed edit falls back to a new message; a channel that cannot edit gets the first heartbeat only, provided its send reports a message id, since a send without one counts as not delivered and the next heartbeat is a new message). `interval`, `max_count`, `text_key` and `text_params` default to the foreground pacing and let a delegated run pace and word its own (`delegation/delegation_heartbeat.py`). Started and cancelled by the stream consumer in `router_stream.py`, which owns the shared state and refreshes `last_activity` on every event. | [OK] |
| router_stream.py | Core | RouterStreamMixin composed into AgentRouter (router.py) via multiple inheritance; the whole consumption of one streamed reply runs inside one `stream_reply_span` (agent run and every edit nest below it; streamed text events add no spans of their own); starts the silence heartbeat of `router_reassurance.py`. `hold_reply` keeps streamed reply text out of the chat while a human still has to approve it. A tool-approval prompt (`_send_interactive_progress`) carries the answer buttons only and no link: everyone who can read the chat can read it. | [OK] |
| router_stream_scrubber.py | Core | Stream content and progress scrubbing utilities: filters `<think>` tags and normalizes raw tool executions into user-friendly Stage descriptions. | [OK] |
| router_stream_throttle.py | Core | Pure time-interval checks for placeholder progress edits during execute_stream. | [OK] |
| channel_data_plane.py | Core | ChannelDataPlaneService: 渠道入站脱敏持久化（凭据遮蔽统一走 harness `redact_sensitive_text`；`is_command` 标记不开回合的命令（诊断命令与群内静音确认），这些行保留但不计入每日配额；入站行的元数据只留 `_LEDGER_METADATA_KEYS` 中的时区字段，附件提取的正文与媒体载荷不落库；出站行的元数据只有 `reply_to_id`）、上下文拉取（排除 agent 自产回复、被点名的消息与 bot/告警噪音行，可按 `since` 限定时间下限；条目时间戳经 `as_utc` 取 epoch，库里读回的时间不带偏移，直接取会把 UTC 墙钟当宿主本地时间）、学习资格打标（`learning_eligible`，默认不标记：仅调用方以 `is_authenticated` 认证的私聊轮次可标记，且发送者不是 `is_untrusted_sender` 判定的 guest 或 paired_member；群聊行（旁听与触发）不认证，一律不标记）与自产回复追溯。 | [OK] |
| identity_scope.py | Core | Team-shared identity resolution: TopicContext + InboundMessage → harness TeamIdentitySpec + `ident:<id>` memory namespace + credential track; `is_untrusted_sender` (SSOT for guest / paired-member predicate) and `resolve_turn_memory_scope` (group, guest and paired-member turns get a memory compartment: stable `ident:` namespace per group chat or per untrusted DM sender, never the owner's `global` / `agent:<id>`; conversation_search disabled; named identity bound with `inherit` shares the channel baseline compartment across its groups). `default_identity_id` keeps namespace-safe ids readable and appends a raw-id digest to any id sanitising would alter, so distinct chats never share a compartment. Pure, no DB/LLM. | [OK] |
| follow_up.py | Core | Proactive follow-up decisions: completion receipts (message-id keyed dedup), lazy stall scan (no daemon; heartbeat-driven for silent groups), muted-set (mute survives inbound), cooldown caps. Pure predicates + best-effort send orchestration. | [OK] |
| sender_admission.py | Core | `check_sender_admitted`: read-only verdict on whether the access policy would let a sender through to an agent turn. Mirrors the admission gates of `resolve_dm_user` / `resolve_group_user` (control-plane forward, group policy + enabled groups / guest @mention, DM policy + ACTIVE pairing incl. verified WhatsApp LID mapping, owner always) without their side effects (no replies, quota, pending pairing, LID binding, ledger write). `is_untrusted_event_sender`: whether the sender is anyone but the owner (an unresolved sender is judged by its ACTIVE admin pairing, a control-plane forward's carried identity also by `is_untrusted_sender`), which decides whether a triggered job runs fenced. Both gate cron event triggers in `pipeline/inbound.py`; `is_sender_admitted` also gates the attachment step of a turn in `pipeline/turn.py`. | [OK] |
| session_gate.py | Core | Sits between Router's consume loop and the per-message handler. Supports optional `on_busy_ack` callback for immediate user feedback when messages are queued or dropped; the queued notice and the queue-full notice are each limited to one per 30 s per session, on separate clocks, so a queued notice never hides the first message a full queue drops (drops within the next 30 s are not announced again). A message that answers a run suspended at a tool approval (`resume_value`) is never merged into text, never dropped by a full queue, and runs before the text queued beside it. Text is merged per sender: a turn runs as the sender of its first message, so in a group the text of another sender waits for a turn of its own, in arrival order (one turn at a time per chat). A merged message keeps the sender-level flags the access policy reads (`is_bot`, `mentioned`, the explicit-mention flag). Replays after a restart and live messages take separate turns, and a turn merged from replays carries the journal entries of all of them. Every turn has a gate-wide unique id and is marked running in the step that picks it, so a message arriving between two turns waits behind the second; a turn ends when the `on_ready` callback returns, and `release_turn(key, turn)` (the watchdog's way to free a stuck one) ends only the turn it names. `is_busy(msg)` tells whether the message's session is running a turn, so the router can settle unaddressed group chatter instead of queueing it. `drain_unstarted()` takes out the text messages that have not started a turn (the debounce buffer and the queues behind running turns; approval answers stay out) and stops the debounce timers, so a shutdown can park them in the inbound journal. | [OK] |
| session_rate_limiter.py | Core | Session-level rate limiting for single-instance self-protection. | [OK] |
| stream_config.py | Config | Unified configuration for streaming components. | [OK] |
| stream_manager.py | Core | Streaming optimization components used by Router for intelligent updates: change tracking, adaptive throttling and the `StreamCoordinator` that combines them with `block_chunker.py` (progress estimation lives in `progress_estimator.py`). | [OK] |
| stream_metrics.py | Core | Provides observability into streaming quality via tracing infrastructure. `stream_reply_span` is the root span of one streamed reply (records a failure by class only); `end_session` puts the session's update decisions, edits and failed edits on the current span (`myrm.stream.*`). | [OK] |
| topic_binding.py | Core | `resolve_bound_topic(resolver, msg)`: the one cascade that picks the binding serving a message: the thread's, else the chat's, else the channel's (`__global__`). The first binding that exists wins even when it names no agent, and the returned context carries the level in `matched_by` (`thread_binding`, `chat_binding`, `channel_binding`). The router (`RouterExecutionMixin._resolve_topic`) serves every inbound turn with it, and the IM commands find the conversation they act on with it (`core/channel_bridge/command_session.py`), so a command cannot pick another binding than the turn it follows. The Telegram `/agent` picker marks the agent that serves the chat with it too (`providers/telegram/hooks.py`). The agent a binding names is its `TopicContext.effective_agent_id`. | [OK] |

## Channel agent bind (`/bind`)

`/bind` persists via `SqlTopicManager.bind_topic` (SSOT). Search-track agents (`prompt_mode=search`) are rejected with `topic_search_agent_rejected` i18n — same rule as Settings channel routing API. Legacy Search binds are purged at `resolve_topic` / `get_all_topics` read time. Team identity: `/bind agent=X identity=NAME identity_scope=shared|private|inherit` attaches a named shared identity (stable id, display-only name); revocation freezes routing to the default agent while retaining stored memory.

## Key Dependencies

- `infra`
- `utils`
