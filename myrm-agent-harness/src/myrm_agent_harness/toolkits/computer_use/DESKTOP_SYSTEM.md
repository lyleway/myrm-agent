# Semantic Desktop Control (SDC) System Design

> Hybrid native desktop automation: accessibility tree + @dref semantic interact, with explicit coordinate vision fallback.

---

## Design Goals

1. **Agent-friendly**: @dref element references from AX/UIA/AT-SPI trees reduce token cost vs full-screen screenshots every step; incremental diff re-sends only the changed refs in continuous-interact scenarios
2. **Semantic-first**: Prefer `desktop_interact_tool(ref=@dref)` over coordinate guessing
3. **Explicit fallback**: `desktop_vision_tool` for canvas-only UIs, empty AX trees, or failed semantic invoke
4. **WebUI parity**: Mirror browser inspector via `DESKTOP_VIEW_UPDATE` SSE + `/webui/desktop/snapshot` REST refresh
5. **Safety**: Key text of the vision `key` action is interpreted once by `keys/` (a closed vocabulary; text outside it, system action keys and a lone `*`/`/`/`+`/`-`/`%`/`=` are refused with a remedy) and its canonical combination is held against the platform's block list there (`keys/blocking.py`, matched by containment, so one more modifier still hits); every refusal is audited as `DESKTOP_KEY_BLOCKED` or `DESKTOP_KEY_REJECTED` with a reason that holds none of the key text. `safety.py` holds the other guardrails — dangerous type-text patterns, and sensitive application guard (`is_sensitive_app`, including terminal/shell apps, the password managers, which the application name alone decides (`Passwords` and `密码`, never a window title), and SelfAppGuard for Myrm/Cursor host UI via bundle_id + host names). Enforced in `desktop_snapshot`, `desktop_interact`, `desktop_vision_action` and the screenshot entry `desktop_vision_capture` (which also refuses while the screen is locked or asleep, worded as "cannot view", and, on macOS, while the application in front cannot be named at all, which is what a missing Accessibility grant looks like: the foreground probe is blank, the light read is tried once more, and a blank name matches no entry of the sensitive-application list, so the capture is refused as the input actions are in that state). Those checks vouch for the screen an action starts from, so the frame an action or a capture returns is checked once more against the application in front of it (`_build_multimodal_response`): by the label of the screen context, which is the frontmost process on macOS and the window title on Windows and Linux, and after an action also by the identity of the foreground window (`read_foreground_identity`: a light read on macOS and Linux, none on Windows, which keeps the label alone; an unreadable identity does the same, because the action has already run). When either names a sensitive application, as when an action has brought one to the front, the model receives the text of the result and no image, and neither that text nor the log names the application or the window title. The checks name the foreground only: a whole-screen frame can still show windows behind it. On top of these, `semantic_gate.py` adds control-level destructive-action HITL: both `desktop_interact` (AX @dref actions) and `desktop_vision_action` (coordinate clicks, via bbox reverse-lookup to the smallest containing element) classify the target against the shared risk lexicon SSOT (`core/security/detection/semantic_risk.py`) and interrupt with fail-closed HITL evidence (screenshot + red-circle highlight) before any high-risk activation. Every `desktop_interact` action except text entry (`fill`, `set_value`, `type`, `fill_credential`) counts as an activation (`hover` and `focus` are delivered as the control's press), so a verb nobody classified is gated too, and a text entry the native route declines is gated once more as the click the bbox fallback delivers

---

## System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    LangChain Tools (3)                      │
│  desktop_snapshot | desktop_interact | desktop_vision       │
└──────────────────────────┬──────────────────────────────────┘
                           ↓
┌─────────────────────────────────────────────────────────────┐
│                    DesktopSession                           │
│  ┌──────────────┬──────────────┬──────────────┬──────────┐ │
│  │ DRefRegistry │ perception/  │ execution/   │Computer  │ │
│  │  (@dref)     │ AX capture   │ bbox healer  │Session   │ │
│  └──────────────┴──────────────┴──────────────┴──────────┘ │
└──────────────────────────┬──────────────────────────────────┘
                           ↓
┌─────────────────────────────────────────────────────────────┐
│              ComputerBackend (macOS / Windows / Linux)        │
│  Screenshot + coordinate I/O via Quartz CGEvent / pyautogui / xdotool │
└─────────────────────────────────────────────────────────────┘
```

`DesktopSession` holds the platform's own backend (`backends/factory.py::create_native_backend`) and never a wrapper in front of it: the accessibility capture, the foreground identity and the sensitive-application guards route on the backend's class, so behind a wrapper a session would read as an unsupported platform.

---

## Workflow

```
desktop_snapshot_tool
    ↓ AX tree with @dref IDs, app/window header (+ optional screenshot with [N] SOM labels) + browser soft-routing hint
desktop_interact_tool(ref=@dref, action=...)
    ↓ per-app approval gate → AX invoke → bbox click only after an unsupported native action → incremental diff follow-up (full-view fallback when unreliable)
desktop_vision_tool (only when AX empty or interact failed)
    ↓ per-app approval gate → foreground permission gate → stale refresh → coordinate actions
```

### @dref identity

Platform captures name their elements by position (`d0`, `d1`, ...), and a position shifts whenever a row appears above it. The registry therefore issues the ids itself (`DRefRegistry.adopt`, called only from `DesktopSession._adopt_capture`): ids only grow and are never reused, and an element keeps its id across captures only when it is in the same application (name and process). Inside that application a non-empty (role, name) that is unique on both sides continues wherever the element moved, and any other element (unnamed, or one of several twins) continues only while its (role, name, bbox) is unique on both sides, that is, while it did not move. Every other element gets a fresh id, and an id that was not carried over is stale: it fails with a `[REMEDY_HINT]` instead of resolving to a neighbour. A diff-mode snapshot is computed against what the model was last shown, lists new, changed and retired ids, and states that every unlisted id is still valid. `_adopt_capture` also runs the sensitive-application check, so the agent snapshot, the approval revalidation and the inspector refresh cannot register the elements of a blocked application.

When an approval delays an action, `desktop_interact` re-reads the application of the approved @dref by name (not the foreground application). If the application has no readable window, or another application or process answers, the action is refused and the registry stays as the model saw it; otherwise the semantic gates, the mirror gate, the delivery and the follow-up snapshot all use the capture the element was resolved from.

### Failure classes of a native action

A native action that failed reports what it proves about delivery (`perception/ax_result.py`), and `desktop_interact` acts on that class alone. **Unsupported** (no permission, no such action, no editable text): nothing reached the element, so the bbox click takes over (for a text entry, which clicks the element before it types, only after the destructive-control gate a click passes; a saved secret takes it only where its keystrokes reach the element's own process, see Credential fill). **Stale** (the element or its window is gone or changed): the old coordinates may belong to something else, so nothing is clicked and the model is told to read the application again. **Unknown** (timeout, killed script, an exception during the action): the action may have been delivered, so it is neither retried nor clicked, and the model is told to check the screen before repeating it. macOS classifies by the AppleScript error number because the message text is localized, and its script settles two cases before it sends anything: the element at the position no longer has the role and name the capture reported (stale; a control without a name is named by its text, as in the capture, so an edit made after the snapshot also answers stale and the next snapshot refreshes the reference), or it lists no press action (unsupported). The first check reads role and name only, so a twin (another control of the window with the same role and name) that takes the position of the target receives the action. A script that cannot be launched, because a control named by its own text is too long for the arguments of one process (about a megabyte) or because the application name, an element name or the text holds a NUL or a surrogate that stands for no byte, delivered nothing and is unsupported too; see `perception/_ARCH.md`. A run that is interrupted while a desktop call is in flight is repaired from the replay-safety table (`agent/tool_management/tool_layers.py`): only `desktop_snapshot_tool` is listed as safe to run again, so a click, keystroke or capture that may have been sent is reported as possibly delivered and the model checks the screen before repeating it (`tests/agent/middlewares/test_dangling_tool_call.py` pins `desktop_vision_tool` as not safe).

### Credential fill

`fill_credential` takes the secret from the vault and never from the model, and only into a control that takes it: a saved password only into a secure input (the roles `is_secure_role` recognises), a TOTP code (a label ending in `-totp`) only into a control that is not secure and whose accessible name names a code (`desktop_session/credential_target.py`, which reads the word rule shared with the browser in `core/security/credential_fields.py`). The refusal comes before the vault is read, so a refused target never sees the secret. The credential's binding (`CredentialBinding.desktop_app_id`) must also name the application in front, compared case-insensitively; an unbound credential, or one bound to another application, is refused before its secret is read (`desktop_session/interact.py`). The call is permission `browser_credential`: a person answers each fill, and no rule, allowlist, AI reviewer or YOLO mode settles it. A native refusal falls back to the coordinate click only where the keystrokes are posted to the element's own process, which is macOS with the target's pid. On Windows, Linux or any other backend the fill is refused before any click: a coordinate click types into whatever holds focus, which may be another application (`execution/healer.py`, `try_bbox_click(secret=True)`). The control that holds the secret reports it as its value in the next capture, and the follow-up snapshot is part of every `desktop_interact` reply. The session therefore remembers each secret the vault filled (`desktop_session/secrecy.py`, the vault's own strings) from before the delivery, and `_adopt_capture` replaces it with `[REDACTED]` wherever it occurs in a control's value, not only when it is the whole value, because typing does not always replace what the control held (a retried fill, or text typed at the caret on Windows and in the bbox fallback). The follow-up snapshot, a later snapshot, the diff, the registry and the inspector all read the masked value. A backend error that a reply quotes (native failure, bbox fallback failure) is redacted the same way. A secret the page shows only in pieces, or as an image, is not recognized. On Windows a text entry goes to `SendKeys` as the key script that types the value literally (`{` as `{{}`, `}` as `{}}`), because a brace in a value would otherwise be read as a key name such as `{Win}`.

### Event loop and foreground read

Every AX capture, element invoke, foreground read and iPhone Mirroring probe of the macOS backend waits on an `osascript` child for up to 15 s, and run on the loop thread that wait stops every other chat of the process (streaming, approvals, heartbeats). `perception/ax_dispatch.py::run_ax_call` therefore runs it on a worker thread for the macOS backend only. The calls touch no in-process AppKit state, and the caller keeps the registry write (`_adopt_capture`) on the loop thread by awaiting the read alone. The Windows and Linux bindings are called inline: the thread rules of UIA (COM) and AT-SPI are not verified. The focus-leak guard of the coordinate fallback (`guard_foreground`) reads the front-most layer-0 window of the window server's stacking order, because NSWorkspace only hears focus changes through an AppKit run loop, which the server process does not run. One read is still synchronous: the context label that every vision reply carries (`screen_context()`, an `osascript` call with a 2 s timeout, read in `DesktopVisionMixin._build_multimodal_response`) runs on the loop thread; twelve calls took 422 ms at the fastest, 452 ms at the median and 714 ms at the slowest, and the loop went without a turn for up to 865 ms.

### Text across the macOS script boundary

The macOS snapshot, element invoke and foreground read (`perception/macos_ax/`) are AppleScript sources that `osascript -e` runs, so a string crossing into one of them must stay data and a string coming out of one of them must not become structure. A string the caller supplies (`query`, `role`, the application name) enters one of these scripts only as a literal (`perception/macos_ax/scripts.py::_applescript_literal` escapes the backslash, then the double quote), so a value cannot end its own literal and add script. The text of a `fill` or `set_value` is not part of the source at all: it is an `argv` item of the invoke script. A text read from the screen (an element's name or value, a window title, an application name, a bundle id) leaves one of these scripts as one field with neither the field delimiter nor a line break: `|` becomes `/`, a line feed or carriage return becomes a space, and everything else, a backslash included, passes unchanged. The snapshot's first line and the foreground read are built with the same handlers, and `perception/macos_ax/capture.py::_parse_ax_output` ends a row only at a line feed, so a value can neither start another row nor rewrite the application id or pid of the first line.

### Exposure and approval layers

The three tools are mounted only in a web chat that has the `computer_use` capability on, on a deployment that supports it (`mount_resolver.py`); IM and Cron runs never see them. Two layers decide whether an action runs. The batch layer asks by default (`desktop_control` is `ASK` in `core/security/types/rules.py`); in YOLO mode it approves desktop calls like any other, after refusing a lone printable operator as a vision `key` before any card. The runtime layer asks once per application, for the application in front before the action is sent and not for the one a key finally lands in: `check_app_approval`, then the server's `DesktopControlGate`, which a sandbox deployment answers by granting. It has no YOLO branch, so YOLO does not skip it. A persistent denial is matched by the exact key and is decided before a stored approval.

---

## Core Components

| Component | Location | Role |
|-----------|----------|------|
| `DesktopSession` | `desktop_session/` | Orchestrator: registry, snapshot, interact, vision, view updates (one mixin per entry point, composed in `core.py`) |
| `create_desktop_tools` | `desktop_agent_tools.py` | LangChain tool factory |
| `DRefRegistry` | `computer_use/dref/registry.py` | Session-scoped @dref map that issues never-reused ids and carries an id across snapshots only for an identifiable element |
| `perception/` | `ax_dispatch.py`, `ax_diff.py`, platform AX | Capture AX tree, incremental diff, invoke elements |
| `recording/` | `synthesizer.py`, `capture_driver.py` | Skill synthesis from events, and `DesktopCaptureDriver`: polls the AX tree, diffs frames into click / type / window-focus events (skipping sensitive apps) |
| `execution/healer.py` | BBox click fallback | When the native route cannot perform the action; never after a stale or unknown outcome |
| `_action_lock` | `desktop_session/core.py` | Session-level async mutex | Serializes mutating interact/vision actions and the Inspector's manual refresh |
| `[REMEDY_HINT]` | `desktop_session/interact.py`, `desktop_session/vision.py` | Self-healing diagnosis | Structured recovery guidance for stale refs and execution failures |
| `ComputerSession` | `session.py` | Screenshot + coordinate I/O |
| `backends/` | `backends/factory.py` | Platform I/O (macOS, Windows, Linux); the factory picks the native backend a desktop session holds |

---

## Platform Support

| Platform | AX Snapshot | AX Invoke | Vision Fallback |
|----------|-------------|-----------|-----------------|
| macOS | Accessibility API (targeted capture by app name; exact name with contains fallback; auto-fallback to foreground when not found) | ✅ (targeted invoke by app name; the found element must keep the snapshot's role and name) | ✅ |
| Windows | UI Automation (targeted capture by process name via shared `_locate_window`) | ✅ (targeted invoke shares `_locate_window`) | ✅ |
| Linux | AT-SPI (pyatspi; targeted capture scoped to a matching application) | ✅ (the key names an application instance; the found element must keep the snapshot's role and name) | ✅ |

> **Targeted scope** (`scope='target'` + `app_name`): captures the target app's main window tree without changing the foreground, on all three platforms. Snapshot and invoke share the same window-location logic on each platform so `@dref` indices stay consistent. When the target cannot be located the call signals it: macOS auto-falls back to the foreground (the header `scope` field reflects `foreground`), while Windows and Linux return an explicit "target window not found" error instead of silently returning the wrong window.

---

## Frontend Integration

| Channel | Payload |
|---------|---------|
| SSE `DESKTOP_VIEW_UPDATE` | screenshot_base64 (SOM-labeled when multimodal agent snapshot or inspector refresh), refs (BBox overlay + `nth` when SOM active), needs_permission |
| SSE `DESKTOP_CONTROL_APPROVAL_REQUEST` | Per-app / foreground approval card in Desktop Inspector: `request_id`, `operation` + `trust_key` bound `fingerprint`, `changed_since_last_grant` drift flag, `withdrawn` clear signal, `reason` (user deny reason surfaced) |
| REST `GET /webui/desktop/snapshot` | Same shape, always with `chat_id`. `source=registry` (automatic refresh: `desktop_*` TOOL_END, approval cards): the elements the agent last registered, numbered and drawn over the current screen. `source=live` (the refresh button): a new foreground capture. 404 `no_registry_snapshot` when there is nothing to show |
| REST `POST /webui/desktop/approval/resolve` | Resolve pending desktop control approval |
| Desktop Inspector | `DesktopLiveView` auto-opens on approval SSE; `DesktopControlApprovalBanner` for Allow/Deny |

Server wiring: `agent._desktop_session` → `AgentGateway.get_active_desktop_session()`.

The Inspector observes and never rewrites what the agent holds. The automatic refresh (`export_registry_view`) never reads the accessibility tree, never writes the registry and never emits a view; it draws the registry's elements over a current screenshot that is made for display only, so the scaler and last image that the coordinate actions convert the model's coordinates with stay as the agent left them. Only the user's manual refresh (`export_inspector_snapshot`) captures anew: it takes `_action_lock`, registers the capture through `_adopt_capture` (a blocked application is refused and drawn as an empty view), and while an action holds the lock (an approval keeps it for as long as the user deliberates) it answers the registry view and writes nothing. Both read the screen guard with its passive probes only: a locked screen or a sleeping display shows no image, and the host's on-demand unlock is never asked for. Deciding whether the application in front is blocked takes an accessibility read that the automatic refresh avoids, so its screenshot shows whatever is on the user's own screen: it is a display image that is not emitted on the event stream and that the frontend only draws in the Inspector panel and the approval card.

---

## Diagnostics

| Surface | Role |
|---------|------|
| `GET /webui/desktop/permissions` | OS grants by default; optional `?probe_capture=true` sets `screen_recording_capturable`. Response includes `all_granted` (grants only) and `capture_ready` (grants ∧ capturable is True). Temporary session closed after probe |
| `CuPermissionInline` (Agent config) | Four-state UX when `computer_use` is enabled locally: verified / grants-ok-unverified / capture_failed / missing (+ API error). capture_failed = grants OK but live probe failed (honest title). First load is grant-only; Recheck uses `probe_capture=true` |
| Settings Doctor `DesktopControl` probe | `check_desktop_permissions_health()` always runs `probe_capture=True`; PASS only when `PermissionStatus.capture_ready`; otherwise WARN for missing grants or `WARN_DESKTOP_CAPTURE_NOT_READY` |
| Action log (`desktop_session/action_log.py`) | One INFO line per `desktop_interact` call, written on every way out: `[DESKTOP] interact verb=… outcome=… fallback=… revalidated=… duration_ms=…`. `outcome` is `delivered`, `unsupported` (the native route and the coordinate click both failed), `stale`, `unknown`, `refused` (a gate or precondition stopped the call before anything reached the element) or `aborted` (an exception ended it before a verdict); `fallback` says the coordinate click was tried; `revalidated` says an approval delay made the call read the application again; `duration_ms` includes the wait for approvals. Each vision screenshot that is refused or withheld is one line `[DESKTOP] vision_capture outcome=refused reason=screen`, `reason=sensitive_app` (refused before the capture), `reason=unidentified_app` (refused because no read could name the application in front, on a platform that always can) or `reason=sensitive_frame` (the frame of an action or a capture is withheld because a sensitive application is in front of it). A line holds no element, text, value, application or window title, and the verb comes from the fixed vocabulary, so the lines can be counted without exposing what was on the screen. The volume equals the call volume of the tools. The server pins this logger to INFO in `app/config/logging.py`, so the lines survive the production WARNING default (`tests/config/test_dev_mode.py` holds the pin) |
| Server regression | `myrm-agent-server/tests/api/health/test_doctor.py::test_desktop_control_probe_in_doctor`; `tests/api/webui/test_desktop_permissions.py` (the permission probe route) |
| Frontend vitest | `DoctorDashboard.desktopControlWarn.test.tsx`; `CuPermissionInline.test.tsx`; `DesktopPermissionsCard.test.tsx` (5 cases); `DesktopControlApprovalBanner.test.tsx`; `DesktopLiveView.permissionBanner.test.tsx`; `lib/desktop/permissionDeepLink.test.ts` (6 files, 22 cases) |
| Deeplink SSOT | `myrm-agent-frontend/src/lib/desktop/permissionDeepLink.ts` |
| Open semantics | Settings `DesktopPermissionsCard` → `openPermissionDeepLink`（deeplink fallback）；Doctor / Agent inline / Inspector → `openPermissionDeepLinkWithGuideFallback(url, platform)`（平台指南 fallback） |
| Trusted apps | `GET/DELETE /webui/desktop/trust/apps` + Settings trusted-apps section（加载失败显示重试，不伪装空列表） |
| Chrome E2E | `tests/e2e/test_desktop_control_approval_chrome_e2e.py` + `tests/e2e/desktop_approval/` — allow_once / allow_session / allow_always→revoke；Darwin：`./myrm-dev test -m chrome_e2e_desktop …` |
| Chrome E2E attach gate | `tests/support/e2e_runtime_guard.py::assert_chrome_attach_health` — shared-attach lane only; item runtimes skip (private preflight already ran) |

Channel security: IM strips `!desktop_*`; Cron denies `desktop_capture` / `desktop_control` (see [SECURITY_SYSTEM.md](../../agent/security/SECURITY_SYSTEM.md)).

---

## Agent Prompt Rules

Injected via server `DESKTOP_CONTROL_RULES` (`myrm-agent-server/app/ai_agents/prompts/shared_rules.py`) when computer use tools are mounted (`mount_resolver.mount_computer_use`; the rules exist in English only, so every locale gets the same bytes and the prompt cache prefix stays stable):

- Workflow order: snapshot → interact
- Prefer @dref; use `set_value` for atomic field replacement; use vision only when AX is empty or interact failed
- Never pass printable operators (`*`, `/`, `+`, `-`, `%`, `=`) as `desktop_vision_tool` `key=` names — use `type` or click calculator/@dref; interact `press` activates the @dref control (not a keyboard key name). Runtime rejects lone operator tokens on vision `key` **before** FG/screenshot revalidation (display-independent) with REMEDY_HINT; approval middleware also auto-denies the same args **before HITL** so users never approve an always-rejected call.
- Targeted scope: to act on a specific app without changing the foreground, snapshot with `scope="target"` + `app_name`, then interact via its `@dref` refs
- Background batching: finish deterministic reversible steps in as few tool calls as possible — never stop mid-sequence to ask whether to continue; only stop for ambiguous identity, fresh coordinates, irreversible actions, or unexpected UI state
- Cheapest check first: visible state → one screenshot; semantic state → one AX query; use both only when they prove different things
- Poll inside the call: wait for async UI states by re-querying within the running tool call instead of asking the model round after round
- macOS permission: ask user to grant Accessibility (and event-posting access when prompted) before retry
- Per-app first approval via Web UI (`DesktopControlApprovalBanner`)

Changing this text is an experiment, not an edit. The rules are model-visible and the evidence about them is narrow:

- Three lines are load-bearing for `muse-spark-1.3-contributor`, measured offline with the real session, tools and renderer over an in-memory world (two models, 910 sessions). Deleting the permission, approval and operator lines together cut the permission sessions in which the model asked the user for a grant from 20 of 22 to 11 of 22 (p=0.007) and the approval sessions in which it stopped after the first denial from 15 of 16 to 3 of 16 (p<0.0001). A first round also saw 4 of 24 sessions send a rejected operator key without the operator line against 0 of 64 with it; the second round did not reproduce that (1 of 12 against 0 of 12), and the line stays. `deepseek-v4.1-flash` ignored the permission and approval lines either way. `myrm-agent-server/tests/ai_agents/test_prompt_integrity.py::TestDesktopControlRules` pins the three lines.
- No deletion or rewording has been shown harmless. Deduplicating the workflow lines (−5% of a call's input) and moving guidance into parameter descriptions (−14%) were indistinguishable from the current text, which rules out only a large regression. `hover`, `focus` and `scroll` stay among the 16 verbs because removing them lowered deepseek's pooled success from 52 of 56 to 43 of 56 (p=0.033) for a saving of 19 tokens.
- A comparison needs a concurrent control in every cell: the current text's blind-input rate (sessions with three or more key presses, typed text or clicks issued while no interface was readable) read 2/22, 4/22 and 9/22 in three adjacent batches. 22 sessions per cell resolve only about +43 points, 66 about +23, 150 about +14.
- The world was synthetic (screens described in text, about 30 elements, fixed content) and the models two; real screenshots, other models and a real device are untested.

---

## Known Limits

| Item | Status |
|------|--------|
| Linux AT-SPI invoke | ✅ implemented (pyatspi doAction/EditableText/grabFocus) |
| macOS press on a disabled control | ⏳ `AXPress` on a disabled button is accepted by System Events and does nothing, so the click is reported as delivered; nothing reads the control back after the press |
| macOS fill or set_value on a control that takes no text | ⏳ The script writes `value` without asking whether the element takes one. System Events accepts the write on a button, a checkbox, a pop-up button and a disabled text field without an error, so the call is answered as delivered, the control is unchanged, and only the snapshot appended to the reply shows it (measured with real `osascript` on the test fixture application with extra controls added); the Unsupported answer that a failed write gets never happens for them. `settable of attribute "AXValue"` tells them apart (true for a text field, a secure field and a combo box; false or absent for the others), and nothing reads it. The snapshot lists `fill` by role alone (`AXTextField`, `AXTextArea`): a disabled text field carries it, while a secure field and a combo box, which a fill does write, do not; the list is only printed and compared in the snapshot diff, and no action decides by it |
| Event loop on Windows and Linux | ⏳ AX calls run inline on the loop thread, so a slow capture pauses the other chats of the process for its duration; macOS runs them on a worker thread (see "Event loop and foreground read") |
| Skill recording capture granularity | ⏳ `DesktopCaptureDriver` diffs foreground AX snapshots, so it observes interactions that change the tree: new elements (click), value changes on interactive roles (type on text entry, click on checkbox/radio/switch/slider), and app switches. Pointer gestures that leave no tree trace (drag, scroll, repeated clicks on an unchanged element) and modifier-key shortcuts (`Cmd+S`) are not captured. Event-driven capture via OS input taps (macOS CGEventTap / Windows SetWindowsHookEx / Linux XRecord) is the upgrade path |
| Desktop control gate (server) | ✅ `DesktopControlGate` + SSE approval card. Local monorepo: `./myrm-dev ready` (editable harness; no PyPI). Release/CI: harness tag → `./myrm-dev harness sync-lock` → commit `uv.lock` before `--frozen` |
| Unattended desktop (Locked Use + Privacy Curtain) | ⚠️ Locked Use 的解锁与回锁：代码就位、未真机验证（单测不算真机，见下一行）；Tauri `curtain_capture_exclusion_ready`（Windows：`RtlGetVersion` build 探测，≥19041）+ 设置 fail-closed ✅；单测 `tests/services/locked_use/`（214，`./myrm-dev test myrm-agent/myrm-agent-server/tests/services/locked_use/`） |
| Locked Use unlock / re-lock on a physical machine | ⏳ 未真机验证：键入序列与租约出口只有单测与 CI 记录，单测不等于真机；真机矩阵跑过后结果补记于此行，有记录前任何对外页面不得把解锁标为已验证 |
| Stream E2E tests | ⏳ `test_desktop_control_approval_chrome_e2e.py` + `tests/e2e/desktop_approval/` — `@pytest.mark.chrome_e2e_desktop`；allow_once / allow_session / allow_always→Settings revoke；**需 macOS + `./myrm-dev ready --chrome` + 后端宿主 Accessibility**（`runner.py` 启动时 `desktop_permissions()`，缺失即 `pytest.fail`；Screen Recording 缺失仅 progress 软告警）；单测 lane：`tests/unit/desktop_approval/`（121，`./myrm-dev test myrm-agent/myrm-agent-server/tests/unit/desktop_approval/`） |
| Onboarding hint when computer_use enabled | implemented (toggle + tooltip + empty state) |
| Desktop browser E2E host grants | the `chrome_e2e_desktop` nodes probe the *backend host* process (`/webui/desktop/permissions`); a backend running in a background bootstrap context reports denied even when your shell has grants — run it from a GUI-session backend or grant TCC to the host |
| Background input (macOS) | ✅ implemented (PID-targeted delivery + foreground guard + window capture; minimized windows and Chromium move/scroll stay limited) |
| Visual approval OS red frame (Tauri) | ✅ macOS and Windows; other platforms: `show_visual_approval_overlay` returns Err + frontend `desktopBridge.isMacOS() \|\| isWindows()` gate (in-app approval card remains fallback) |
| Cloud-hosted sandbox (control plane) | Locked Use requires the user’s **local Tauri shell** on macOS; Privacy Curtain and the OS overlay require it on macOS or Windows. Cloud VMs have no user lock screen or Myrm desktop IPC — fail-closed; use in-app approval and browser/desktop inside the sandbox only. |
| Interact verbs on macOS | ⏳ Every verb except the text verbs (`DESKTOP_TEXT_ACTIONS`) reaches the element as one `AXPress`, and the approval gate treats each as an activation: `hover` and `focus` press, `dblclick` presses once, and `toggle`, `check`, `uncheck`, `expand`, `collapse` press without reading the state first (two presses on a fixture checkbox read 0, 1, 0). `scroll` has no native route and no coordinate fallback and is refused |
| Third-party applications | ⏳ The AX walk (time, recall, twin elements, timeout isolation) was measured only on the project's own fixture application. The light foreground read took 453 ms at the median and 750 ms at the slowest over twelve calls with Accessibility granted; what a missing grant returns was not observed |
| Windows and Linux in real applications | ⏳ Only doubles and the CI jobs `windows-computer-use` and `linux-computer-use` (Xvfb) have run: the Windows `SendKeys` escape on real controls, the `uiautomation` thread model, a real X11 or Wayland foreground read, and the frame check where the platform reports a window title as `active_window` (macOS reports the process name) are unverified |
| Twin elements at delivery | ⏳ On macOS and Linux the check before delivery compares role and name only (`perception/macos_ax/scripts.py::_ELEMENT_HANDLERS`, `perception/linux_ax.py`), so when a twin takes the position of the target (a control before the target goes and the twin after it moves up, or a twin comes in just before it) the action reaches the twin. This follows from the code: no run has put a twin in that position, and how often a real window holds twins is unmeasured |
| Screenshot gate under unattended use | ⏳ On macOS a screenshot is refused with `reason=unidentified_app` when neither the probe nor the light read can name the application in front. What they return while the screen is locked or the Privacy Curtain is up was not observed, so an unattended run might be refused where it was not before the gate |
| Strings in the snapshot launch | ⏳ `perception/macos_ax/capture.py::_run_ax_snapshot` makes none of the launch checks of the invoke path. An application name or `query` that holds a NUL raises `ValueError`, one that holds a surrogate that stands for no byte raises `UnicodeEncodeError`, and one that makes the script longer than about a megabyte raises `OSError` (`E2BIG`), out of `capture_ax_snapshot`: reproduced for an application name, and for a `query` with a NUL; a `query` of the other kinds and a `role` are built into the script the same way and were not run on their own. `desktop_snapshot` catches only the permission and empty-tree errors (read from its `except` clauses, not run). The invoke path answers the same strings as unsupported |

---

## Decisions Not Taken

| Not done | Why | Reopen when |
|----------|-----|-------------|
| Native AX channel (`AXUIElementRef` handles with `CFEqual`) instead of AppleScript position indexes | The AppleScript channel with a (role, name) check before delivery is in place and was verified on the fixture application only; traversal time, recall and timeout isolation on third-party applications are unmeasured | Third-party device data, plus the frequency of `stale` and `unknown` outcomes in the action log |
| Electron accessibility switch (`AXManualAccessibility`) | Nothing in the code sets it; in the old tool form vision steps outnumbered interact steps 1,739 to 110, for a reason nobody established | The action log shows empty AX trees as the main reason for vision use |
| Windows pre-delivery identity check and a Windows thread model | Not verified on a real Windows application; `uiautomation` binds to a thread and COM (inference) | A Windows device |
| True double-click, state-aware `check`/`uncheck`/`expand`/`collapse` with read-back, a real `focus` (`AXFocused`) | Used 0 to 2 times in 110 legacy interact steps; `click` already focuses a text box | The action log shows use, or a wrong toggle is reported |
| Visual stale-coordinate protection (compare the screenshot a coordinate came from with the screen now) | No incident and no usage evidence; it needs a screenshot comparison with a wide design space; re-validation on the vision path only captures again | An incident |
| Changing the element row (`bbox=` and `actions=[…]` are 61% of a row's 23.8 tokens), capping `name`/`value` length (only the 100,000-character tool result bounds it), or moving the 500-element cap (every platform truncates silently past it) | The numbers come from synthetic data, and no model data shows whether the model relies on `bbox` (the vision fallback reads coordinates) or `actions` (verb choice) | The action log carries real element counts and row lengths, then a replay measures each change |
| Chinese twin of the desktop rules | Every locale receives the same bytes so the prompt-cache prefix stays stable; a Chinese twin would need a parity test to stay in step with the English text | The action log, with the session language, shows clearly more failures in Chinese sessions |
| One merged desktop tool, as a competitor ships | Every call's schema would carry all parameters (23 in the competitor: 658 tokens of parameter text), and approval, the safety table, the frontend, the recorder and the target registry name the three tools (at least 46 files) | Not recommended |
| Search-then-load for the three tools | They are already an `EXTENDED` layer, mounted only when the user enables `computer_use` | Data on how often a session enables desktop control and never uses it |
| Rewording the model-visible rules: deduplicating workflow lines, moving guidance into parameter descriptions, the mixed-route block's fourth clause (it promises an OS-dialog warning that no output carries; −39 tokens, hybrid sessions only), a `query` wording, exact tool names in browser hints | None was shown harmless and the gains are 4% to 14% of a call's input ("Changing this text"); shorthand tool names are the repository's usual writing (25 shorthand against 36 exact names in the browser toolkit), and no wrong call came from them in 7,130 product-database steps or 5,307 replayed calls | A prompt-token budget becomes a problem, or evidence that a clause causes wrong behavior: then a concurrent-control measurement, and a count of calls to tools that do not exist |
| Closing the residual frame checks: the annotated screenshot attached to a snapshot is not checked again (it is taken after the AX capture that already passed the sensitive list, so only a foreground change in between can mismatch); Windows has no identity read, only the window-title label; the whole screen is judged by the foreground application; a sub-second gap separates the screenshot from the check | Closing them means one more foreground read before the snapshot returns, and nothing shows it has happened | A report of a sensitive frame reaching the model after a `capture_refused(sensitive_frame)` |
| Narrowing the sensitive-application match (by exact id, or by application name only) | Substring matching on application name and window title refuses ordinary pages whose title holds a short keyword; probed on the current code: `Purchase order #4821 - Acme Shop` (`chase`), `Isaac Newton - Wikipedia` (`wt`), `Clark County Library` (`lark`), `Hypertension notes` (`hyper`), `Bankruptcy law` (`bank`) and `Warp speed` (`warp`) were refused. The title match is also what catches a bank page in a generic browser | The `capture_refused` counts in the action log show false refusals dominating the refusals |
| Escaping the `iphone_mirror.py` window read | It splits title and geometry on one `\|`: a title that holds one shifts the geometry segment (the geometry reads as unknown and the title is cut at the bar), and the title comes from `com.apple.ScreenContinuity`; whether other content can reach it is unchecked. Characters other than `\|`, LF and CR (tab, U+2028, vertical tab) pass the snapshot escape unchanged | Someone adds an AppleScript read that puts screen text in front of the model: use the escape handlers and line framing, never a delimiter |
| Desktop tools in Cron | Cron mounts no desktop tool; opening it needs a Cron approval and unattended-settlement design plus demand evidence; a competitor's scheduled jobs deny approval-needing actions by default | User demand, and a scheduled-task approval design that covers desktop control; a pre-trusted application list is not the way back |
| Telling twins apart at delivery with the bounding box | A position that changed is also the ordinary result of scrolling, resizing or moving the window, so comparing it would answer `stale` for the right element and cost the model another snapshot; whether twins ever trade positions in a real window is unmeasured | A report of an action that reached a twin, or a measurement on third-party applications of how many named controls of one window share a role and name |
| Naming the foreground for the screenshot gate from `NSWorkspace` or the window list instead of System Events | The System Events read gives the name, window title and app id that the sensitive-application match reads, and took 453 ms at the median over twelve calls. The other two were measured for the application name only, in the development process and not in the packaged sidecar: `NSWorkspace.frontmostApplication()` read without a run loop named the same application as System Events in 19 of 23 samples (0.003 ms) and in 23 of 23 after a 50 ms run-loop pump (57.8 ms median), and the owner of the top `CGWindowList` window in 23 of 23 (6.8 ms median) | Reports of slow screenshots traced to the gate's read, or an identity read that carries the window title without System Events |

---

## References

- Browser parity: [BROWSER_SYSTEM.md](../browser/BROWSER_SYSTEM.md)
- Module index: [_ARCH.md](_ARCH.md)
