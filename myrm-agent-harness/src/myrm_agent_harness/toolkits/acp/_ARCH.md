# acp/

## Overview
ACP toolkit: Myrm delegating work to external agents (ACP agents, CLI agents, app-server agents). Provides lazy-loaded access to the runtime components. The opposite direction, an IDE driving Myrm over ACP, is [agent/acp](../../agent/acp/_ARCH.md); nothing here depends on it.

Detailed design: [ACP_SYSTEM.md](ACP_SYSTEM.md)

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | ACP toolkit entry point. Provides lazy-loaded access to the runtime components for delegating to external agents | ✅ |
| acp_agent_tools.py | Core | Invoke external ACP-compatible agents (`invoke_acp_agent_tool`, `create_invoke_acp_agent_tool`); the host names the workspace every delegated turn starts in and, as a function asked at each call, the extra folders that turn may work in (`roots`: grants change while a conversation goes on), and the tool hands the model's task to the agent as written. A failed turn is reported with what the agent had said and done (`failure_receipt`), and its task is run again, once, only when the agent crashed before its first tool call; each failure is logged as `acp_invoke_error` with its category, tool calls, elapsed time and attempts. | ✅ |
| context_brief.py | Core | The earlier conversation of a chat, handed to an external agent session that starts fresh: `BriefTurn` (one user or assistant message as plain text) and `HistoryProvider` (the host's function that returns them, asked only when a session starts fresh), and `brief_prompt`, which renders them as ONE bounded record in front of the real prompt. Plain message text only, each message masked for secrets (a window past the cut is scanned first, so a key across the cut is still masked) and cut to 4,000 characters, invisible characters escaped, forged record tags neutralized, every tag carrying one random nonce, the newest unbroken run that fits `RuntimeConfig.history_token_budget` kept and the number of messages left out stated, and an introduction saying the record is background rather than instructions. A provider that fails costs the record only (WARNING `history_brief_failed`). `history_relayed_event` is the status update that tells the host the record was handed over. | ✅ |
| client_identity.py | Config | `ClientIdentity` — the name, title and version a host announces to every agent it starts (`RuntimeConfig.client`): one identity for the ACP `initialize` and the Codex app-server handshake; the name is restricted to what an agent repeats verbatim in its user-agent string, the string the host reads the Codex server version from | ✅ |
| delegate_report.py | Internal | What a delegated turn reports: its usage and counts, the title-only notice steps the UI words itself, the note the model gets when an agent stopped before it finished, and the receipt it gets when the turn failed (`DelegatedTurnError` carries the failure's category, the output and the tool calls the agent had produced; `failure_receipt` is the one place that words it). | ✅ |
| delegate_turn.py | Core | `run_turn_and_collect`: one delegated turn run to its end. The turn's text becomes the reply (cut at the agent's `max_response_chars`), its tool calls are counted against `max_turns`, its usage is summed, a stop that is not a finished turn gets its note, and each status the turn reports goes to the host's progress sink: the host notices it knows (`_HOST_NOTICE_STATES`, and `mcp_not_attached` only when it names `MEMORY_SERVER_NAME`) become the title-only steps the direct stream shows, in the same state; a token cancel stops the agent process; a turn that ends in an error raises `DelegatedTurnError` with the output (cut the same way) and the tool calls it had by then. `invoke_acp_agent_tool` calls it once per attempt. | ✅ |
| mcp_servers.py | Config | The MCP servers a host hands a delegated agent: `StdioMcpServer` (a program the agent starts) and `HttpMcpServer` (an endpoint it connects to over streamable HTTP, with the headers it connects with, a credential among them), checked when built (a name of letters and digits joined by single `-` or `_`, because agents build `mcp__<name>__<tool>` names from it and no `__` may hide inside; an `http(s)` URL with a host) and keeping `env`, `headers` and the URL out of `repr` and error messages. `read_only` says the server's tools only read, so a `safe` agent runs them without asking; `read_only_names` lists those of a turn. `MEMORY_SERVER_NAME` is the server that gives an agent the user's memory. | ✅ |
| status_updates.py | Config | ACP status_update vocabulary: the notices a turn reports to its host, each a `status_update` event a host renders for the person: `ContinuityStatus` (the conversation an agent recorded is not continued), `StopReason` (why an agent ended a turn: only the endings the user must hear about have a notice), the host notices of a turn that ran without something it was given (`images_not_sent_event`, `mcp_not_attached_event`, `roots_not_attached_event`) and `unapproved_write_event` (a write a `safe` agent completed without a host permission), with the factories that build them. | ✅ |
| types.py | Config | ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, including `RuntimeConfig.history_token_budget` (how much of the earlier conversation a fresh session is given) and `normalize_roots` (the extra folders of a turn, each in one spelling, the workspace left out) | ✅ |

| Submodule | Description |
|-----------|-------------|
| auth/ | Subscription authentication for external CLI backends. See [auth/_ARCH.md](auth/_ARCH.md). |
| core/ | Shared infrastructure — CLI backend detection and the process probe it shares with the login-state checks. |
| drivers/ | The contract of every known external agent: login, transport, launch and permission facts. See [drivers/_ARCH.md](drivers/_ARCH.md). |
| runtime/ | ACP Runtime backends — unified interface for ACP and CLI agents. |
| toolchains/ | Isolated toolchain manager for external CLI agents. See [toolchains/_ARCH.md](toolchains/_ARCH.md). |

## Key Dependencies

- `myrm_agent_harness.core`
- `myrm_agent_harness.utils`
- Optional: `[acp]` → agent-client-protocol (`runtime/acp/`; shared with the inbound server in `agent/acp/`)
