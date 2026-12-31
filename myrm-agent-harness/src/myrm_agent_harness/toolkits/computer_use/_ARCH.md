# computer_use/

## Overview
Semantic Desktop Control (SDC) toolkit. Enables AI agents to snapshot and interact
with native desktop applications via accessibility trees (@dref) with coordinate vision fallback.
Detailed design: [DESKTOP_SYSTEM.md](DESKTOP_SYSTEM.md).

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Exports create_desktop_tools, create_desktop_session, exclude_capture_windows | ✅ |
| types.py | Config | Shared types: ComputerAction, DesktopInteractAction, `DESKTOP_TEXT_ACTIONS` (the verbs that only enter text; every other verb counts as an activation for the semantic gate), ScreenInfo, ActionResult, PermissionStatus, ExecutionMode, ForegroundPermissionCallback, ScreenUnlockCallback, ComputerUseConfig | ✅ |
| capture_probe.py | Core | PNG capturable probe (center-sample non-black/white) for PermissionStatus.screen_recording_capturable | ✅ |
| capture_exclusion.py | Core | `exclude_capture_windows(session, titles)`: hands a host's overlay window titles to the backend that captures the screen, resolved inside the package so hosts never reach into private attributes; `False` = the backend cannot exclude windows (e.g. Linux) | ✅ |
| capture_title_contracts.py | Core | `SNAPSHOT_ONLY_EXCLUDED_CAPTURE_TITLES`: click-through OS overlays excluded from full-screen captures only (aligned with desktop window titles) | ✅ |
| app_identity.py | Core | Stable trust keys: `resolve_trust_key`, `trust_key_matches` (bundle_id / win exe / linux app id) | ✅ |
| iphone_mirror.py | Core | iPhone Mirroring (`com.apple.ScreenContinuity`) probe (`probe_iphone_mirror_state`), viewport bounds & state gate | ✅ |
| safety.py | Core | Dangerous type-text guardrails, sensitive app guard (incl. terminal/shell + SelfAppGuard via bundle_id / host names; a refusal names the matched application or keyword and never the window title, and the keyword list takes no user configuration), iPhone Mirroring connect popup guard, lock-screen & physical sleep hard interruption (owns the model-facing refusal wording for an unusable screen — `SCREEN_LOCKED_REFUSAL` / `DISPLAY_SLEEPING_REFUSAL` for input, `SNAPSHOT_*_REFUSAL` for snapshots — reused by `ScreenGuard`), foreground permission classification | ✅ |
| semantic_gate.py | Core | Control-level semantic risk gate (SSOT lexicon: `core/security/detection/semantic_risk.py`): AX interact gate (`enforce_desktop_interact_guard`: every action but text entry is gated, so a verb nobody classified is too) + vision coordinate gate with bbox reverse-lookup (`enforce_desktop_vision_guard`, `resolve_coordinate_target`), both fail-closed HITL interrupts with screenshot evidence + red-circle highlight payload | ✅ |
| screen_detector.py | Core | Microsecond native desktop lock-screen & sleep detection (Quartz C-API / OpenInputDesktop / loginctl) with 200ms throttling cache; `is_locked_or_unknown()` is the backends' lock reading (LOCKED/UNKNOWN refuse, SLEEPING/UNLOCKED do not — a sleeping display is answered by `is_display_asleep`, never by a lock-screen unlock); `hid_idle_seconds()` human-presence primitive (seconds since the last hardware input event, macOS only, uncached, `None` = unknown); `requires_authentication()` pre-typing gate — session flag ∧ kernel `IOConsoleLocked` bit read via `ioreg -r -d 1 -k`, both signals read fresh on every call, and every unreadable input (nil dictionary, missing flag, subprocess failure/timeout, unparseable output, non-macOS) fails closed to False | ✅ |
| screen_guard.py | Core | `ScreenGuard`: the single lock / sleep gate of `ComputerSession` and `DesktopSession`; a locked probe first gives the host-registered `ScreenUnlockCallback` one chance, then the re-probe alone decides | ✅ |
| screenshot_processor.py | Core | Binary-search downsampling pipeline | ✅ |
| coordinate_scaler.py | Core | DPI-aware coordinate transformer | ✅ |
| som_overlay.py | Core | SOM numbered overlay on JPEG; agent path when `include_screenshot=True`, inspector refresh when screenshot captured; stable [N]↔@dref map (cap 80) | ✅ |
| session.py | Core | ComputerSession orchestrator (screenshots, coordinate I/O, screen and user-control guards; `key_platform` is the platform whose key names the backend takes, and `key_press` hands the backend the combination it is given because the tool entry has already interpreted it); its permission gates come from `ComputerPermissionMixin` | ✅ |
| session_permissions.py | Core | `ComputerPermissionMixin`: foreground permission gate (`check_foreground_permission`), per-application approval (`check_app_approval`, which looks up the foreground application without freezing the event loop on macOS), the grants kept for the session and the operation-scoped foreground waiver | ✅ |
| desktop_agent_tools.py | Core | 3 LangChain tools: snapshot / interact / vision | ✅ |
| envelope.py | Core | Intent envelope contracts (`IntentEnvelopeSpec`), modal window trust hierarchy, and app-boundary and step-budget checker (`check_envelope_action`); key combinations and typed text are judged elsewhere (`keys/`, `safety.py`) | ✅ |
| mcp_server.py | Surface | MCP server adapter exposing desktop tools (DesktopMCPServer, register_desktop_mcp_tools) to external agents | ✅ |

| Submodule | Description |
|-----------|-------------|
| backends/ | Platform I/O: one subpackage per platform (macos/, linux/, windows/), `factory.py` (the native backend of the host OS, the one both session factories hold) — see [backends/_ARCH.md](backends/_ARCH.md) |
| keys/ | Key interpretation: `interpret_key(text, platform)` turns the key text of the vision `key` action into one canonical combination or a refusal that carries its remedy; `exit_names` gives the names of the platform's input layer for a combination, which each backend asks for itself; the vocabulary, grammar, lone-operator and system-action-key refusals live here; `admit_key` adds the per-platform block list of key combinations (`blocking.py`, matched by containment, so one more modifier still hits; `meta+l` only where it locks the screen) and returns a refusal with its audit decision — see [keys/_ARCH.md](keys/_ARCH.md) |
| desktop_session/ | DesktopSession: AX snapshot, @dref registry with one write entry (`_adopt_capture`), action lock serialization, self-healing remedy hints, shared approval revalidation, iPhone Mirroring connect-prompt gate (interact hard-deny / vision probe gate / snapshot gate banner), DESKTOP_VIEW_UPDATE, inspector exports that only observe (`export_registry_view` over a current screenshot, `export_inspector_snapshot` as the manual refresh under the action lock), one structured log line per `desktop_interact` call and per refused or withheld vision screenshot (`action_log.py`); one mixin per tool entry point — see [desktop_session/_ARCH.md](desktop_session/_ARCH.md) |
| perception/ | AX tree capture, incremental diff, overlay role SSOT, renderer, ax_dispatch — see [perception/_ARCH.md](perception/_ARCH.md) |
| execution/ | BBox click healer fallback — see [execution/_ARCH.md](execution/_ARCH.md) |
| dref/ | @dref types, registry, errors (internal submodule) |
| recording/ | Desktop workflow skill recording, event clustering, Tool Lifting & SKILL.md synthesis — see [recording/_ARCH.md](recording/_ARCH.md) |

## Architecture

```
Agent → desktop_agent_tools (3 tools)
          → DesktopSession (semantic orchestrator)
              → DRefRegistry (@dref)
              → perception/ (AX snapshot + invoke)
              → execution/healer (bbox fallback)
              → ComputerSession (screenshot + coordinate I/O)
                  → ComputerBackend (Protocol: macOS / Windows / Linux, from backends/factory.py)

Plain ComputerSession (create_computer_session: permission probes)
          → ComputerBackend (the same native backend)
```

## Tool Surface

| Tool | Purpose |
|------|---------|
| desktop_snapshot_tool | AX tree with @dref IDs and app/window header; optional screenshot |
| desktop_interact_tool | Semantic action on @dref (click/fill/set_value/type/fill_credential/press/…) |
| desktop_vision_tool | Explicit screenshot/coordinate fallback |

## Key Design Decisions
    
1. **Semantic-first**: AX/UIA/AT-SPI tree → @dref interact; vision only when AX is empty
2. **View updates**: `desktop_snapshot` emits `DESKTOP_VIEW_UPDATE` via ToolProgressSink for frontend Desktop Inspector
3. **Safety in session**: the vision `key` text is interpreted once at the entry (`keys.admit_key`) **before** FG/screenshot revalidation: text outside the grammar and vocabulary, system action keys and lone printable operators (`* / + - % =`) are refused with a remedy, and the platform's block list (`keys/blocking.py`) judges the canonical combination by containment (every spelling of one combination is one entry, one more modifier still hits); every refusal is recorded as `DESKTOP_KEY_BLOCKED` (block list, system action key) or `DESKTOP_KEY_REJECTED` (text that is no key), with a reason that holds none of the key text; the approval batch processor auto-denies a lone operator **before HITL** (`operator_as_key_deny_message`, which asks `keys.operator_rejection`); dangerous type-text patterns (also pre-FG); sensitive application guard (`is_sensitive_app`, including terminal/shell apps). Enforced in `desktop_snapshot`, `desktop_interact`, `desktop_vision_action`, `desktop_vision_capture` (the same screen and sensitive-app checks as the snapshot, and on macOS also while the application in front cannot be named; refused as "cannot view"), and approval middleware
4. **Multimodal responses**: Vision capture/actions return text + JPEG image blocks; the frame is checked once more against the application in front of it (the action may have brought a sensitive one to the front), and then the result is the text alone
5. **Platform auto-detection**: reuses `detect_platform()` from code_execution
6. **Security & Re-validation**: shared `_revalidate_if_stale_after_approval()` after approval delay — interact re-reads the application of the approved @dref and verifies the element; vision refreshes screenshot/scaler
7. **Credential Vault integration**: `fill_credential` resolves secrets without exposing them in LLM context: a password goes only into a secure input and a TOTP code only into a code-named control (`desktop_session/credential_target.py`, refused before the vault is read), the call is permission `browser_credential`, the control that holds the filled value is registered as redacted in every later capture, and backend errors in the reply never quote it
8. **Permission probing**: `check_permissions(probe_capture=False|True)` — default grant-only; `probe_capture=True` sets `screen_recording_capturable`. Doctor always probes capture; Inline first paint is grant-only, Recheck uses `?probe_capture=true` (also on verified tone to re-probe stale grants). `all_granted` = OS grants only; `capture_ready` is True **only** when `capturable is True` (None = not probed ≠ ready). Missing Pillow ⇒ capturable False (cannot verify). Inline four-state UX: verified / unverified (`capturable is None`) / capture_failed (`grants OK` + `capturable is False`, title must not say “missing permissions”) / missing (OS grants incomplete). While `loading`, shell uses muted/neutral tokens (not missing amber). Windows deeplinks point at OS/docs URLs only.
9. **Desktop control gate**: `check_app_approval` on interact and vision mutating actions; uses snapshot meta or `inspect_backend()` fallback; `check_foregroundPermission` for coordinate/healer paths with operation-scoped waiver after app approval. Server `DesktopControlGate` via `ForegroundPermissionCallback` (empty app fail-closed). LOCAL `background_strict`; sandbox auto-grants. SSE `desktop_control_approval_request` opens Desktop Inspector; resolve `POST /webui/desktop/approval/resolve`. Persist `{workspace}/.agent/desktop_control/approved_apps.json` keyed by stable `app_id` when available; list/revoke via `GET/DELETE /webui/desktop/trust/apps`
10. **Action Serialization & Self-Healing**: `DesktopSession` enforces session-level concurrency control via `asyncio.Lock()`, serializing mutating desktop actions (`desktop_interact`, `desktop_vision_action`) while keeping AX snapshots non-blocking. Stale references (`DRefStaleError`) and invocation/fallback failures return structured `[REMEDY_HINT: ...]` to guide LLM self-healing without hallucinated retries.
11. **Human Takeover Gate & Hard Refusal**: whether a person drives the desktop is the process-wide `UserControl` (`utils/runtime/user_control.py`); `ComputerSession` / `DesktopSession` only consult it (`user_control`, `observed_generation`), nothing is pushed into sessions. `create_desktop_tools` fences all three desktop tools behind it: while a person drives, every tool waits; afterwards `desktop_interact_tool` and any `desktop_vision_tool` action other than `capture`/`screenshot` return a "look again" notice until `desktop_snapshot_tool` or a vision capture has succeeded. Session-level `_ensure_not_user_takeover()` still guards every mutating session call (`click_at`, `type_text`, `key_press`, `desktop_interact`, ...) and raises `UserControlTimeoutError` after 600s, so the desktop stays locked rather than act behind the person's back. Stopping the run ends a wait on a person: `UserControl.wait_released` races the run's cancel token (one poll interval), so the gate's wait and the session guard's wait both end, and `create_desktop_tools` passes `cancelled_result` so the tool returns "Not run: the run was stopped while a person was driving the desktop." instead of raising (desktop tools have no cancel boundary of their own); the person keeps control and a stop that did not meet the person's hold is not reported as one. The fence is tool-level: it does not stop processes the agent started itself (bash).
12. **Intent Envelope & Non-Interruptive Runner**: Pre-flight consent envelope establishes a bound on target applications, maximum lease steps and an idle deadline. Actions strictly inside the envelope bypass repetitive approval popups, dynamically escalating to approval only on boundary overflow, quota exhaustion or an idle timeout. The envelope never judges key combinations or typed text; `keys/` and `safety.py` do.
13. **Desktop Lock-Screen Guardian & Physical Sleep Gate**: Real-time OS-level detection of lock screen and display sleep states (macOS Quartz `CGSessionCopyCurrentDictionary`, Windows `OpenInputDesktop`, Linux `loginctl LockedHint`, headless/CI auto-bypass). Microsecond-level hard refusal on all mouse/keyboard inputs (`ScreenLockedInterruptionError`), snapshot redaction to prevent multimodal LLM hallucination loops on black/login screens, and `reanchor_visual_state()` self-healing on unlock. All gates go through `ScreenGuard` (`screen_guard.py`). The harness never unlocks a screen itself: a host may register a `ScreenUnlockCallback` via `set_screen_unlock_callback()`, which is awaited once when a guarded action finds the screen locked (on-demand unlock). The guard then re-probes and trusts only that probe, so a host that claims success on a still-locked screen cannot open the gate and a failing host leaves the refusal unchanged. A successful recovery discards pre-lock visual state (`DRefRegistry.clear()` turns every earlier @dref stale, forcing a fresh snapshot). Sleeping displays are not the host's to fix and stay refused.
14. **Overlay-aware pointer guard (macOS)**: when the host injected excluded-capture window titles through `exclude_capture_windows` (a privacy overlay is up), global-HID coordinate pointer actions (`click` / `mouse_move` / `scroll` / `drag`) hit the topmost window — the overlay — instead of the target app, and the overlay reads the synthetic event as a passer-by touch. `MacOSBackend._pointer_occluded()` therefore fails closed (`ActionResult(success=False)` with a `[REMEDY_HINT]` pointing at `@dref` / keyboard actions) while an overlay window is on screen. PID-targeted delivery (`has_input_target()`), keyboard actions, sessions without injected titles, and other platforms are unaffected. The same title set drives full-screen capture exclusion and this guard, so only an overlay that captures clicks may be named; a click-through overlay must stay out of the set or it would block the agent's own pointer actions.
15. **@dref identity and the single registry write**: the registry issues the @dref ids (never reused; an element keeps its id across snapshots only inside the same application: by a unique non-empty (role, name), or, for unnamed and twin elements, while its (role, name, bbox) is unique and unchanged), so a remembered id either still names the same element or fails as stale. Every capture (agent snapshot, approval revalidation, inspector refresh) enters the registry through `DesktopSession._adopt_capture`, which runs the sensitive-application check first — see [DESKTOP_SYSTEM.md](DESKTOP_SYSTEM.md).
16. **Failure classes of a native action**: a failed AX invoke reports an `AxFailure` (`perception/ax_result.py`): only an unsupported action falls back to the bbox click; a stale element is not clicked at its old coordinates, and an action of unknown outcome is not retried. On macOS the script first checks that the element at the position still has the role and name the capture reported, so a position that now holds another control is answered stale instead of being pressed (the check reads role and name only, so two controls of one window that share both are not told apart). Both are reported to the model with a `[REMEDY_HINT]` — see [DESKTOP_SYSTEM.md](DESKTOP_SYSTEM.md).

## Key Dependencies

- `dref/` (@dref registry submodule)
- `utils/runtime/user_control` (process-wide human-control hold + tool gate)
- `core/security/credential_vault` (fill_credential vault resolution)
- `code_execution` (platform detection)
- `PIL`, `pyautogui`, platform AX libraries (see backends/)
