# macos_ax/

## Overview
macOS Accessibility backend of Semantic Desktop Control: an AppleScript (System Events) snapshot, an element invoke and a foreground probe. The package facade exports the four entry points the platform dispatcher (`perception/ax_dispatch.py`) calls.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Facade | Exports `capture_ax_snapshot`, `inspect_foreground`, `invoke_ax_element`, `read_foreground_meta` | ✅ |
| scripts.py | Core | The osascript text and how a script finds its process: snapshot script builder (whole app, query, role filter), `_ELEMENT_HANDLERS` (how the role, name and value of an element are read, a password field resolved by its **subrole** before the `value` read, and how an element is compared with the identity a capture reported; the snapshot and the invoke script embed the same text, so a row and its check cannot drift), invoke script builder (acts only on the element whose role and name its arguments name: `STALE` before anything is sent, `UNSUPPORTED` when the element lists no `AXPress`, one `AXPress` otherwise and never a mouse click), application selector (bundle id for known apps, exact name with a contains fallback), element cap and role filter. A caller-supplied string (query, role, application name) enters a script only as a literal that cannot end itself early (`_applescript_literal`); a text read from the screen leaves it only as a field with neither the field delimiter nor a line break (`_ESCAPE_HANDLERS`, and `_META_LINE_HANDLER` for the application name, window title and bundle id of the first line). Nothing here executes a process | ✅ |
| capture.py | Core | `capture_ax_snapshot` (targeted capture by app name, auto-restore of minimized windows, foreground fallback when the target is not found), `_run_ax_snapshot` (15 s timeout), `_parse_ax_output` (a row ends at a line feed alone, so a Unicode line separator inside a value stays in its row), `MacAxSnapshot` | ✅ |
| invoke.py | Core | `invoke_ax_element`: one element action by the backend key a capture produced, with the role and name that capture reported (10 s timeout; two controls of one window that share both are not told apart). The answers the script gives before it sends anything (`STALE`, `UNSUPPORTED`), a launch that cannot happen (`UNSUPPORTED`: the script never ran), either refused by the kernel for the size of its arguments or caught before it by `_launchable` because a name, text or application name holds a NUL or a surrogate that stands for no byte, and a failure's `AxFailure` class, taken from the AppleScript error number rather than the localized text, are mapped here (see `perception/_ARCH.md`) | ✅ |
| foreground.py | Core | `inspect_foreground` (frontmost app name, window title and bundle id, blank where unreadable), `read_foreground_meta` (single osascript read of the app name, window title and bundle id, with no tree walk and no window touched; the fallback of `inspect_foreground` and, through the dispatcher, the light read of the vision frame check; its line is built with the escaping handlers of `scripts.py`) | ✅ |

## Dependencies

- `computer_use/dref/` (POS: @dref types and AX errors)
- `computer_use/backends/macos/permissions.py` (POS: System Settings deep links injected into the permission error)
- `computer_use/perception/ax_result.py` (POS: `AxInvokeResult` and the `AxFailure` class of a failed action)
- Used by `perception/ax_dispatch.py` through the facade

## Architecture Overview

```
ax_dispatch ──▶ __init__ ──▶ capture.py ──▶ scripts.py
                         ├─▶ foreground.py ──▶ capture.py
                         │                 └─▶ scripts.py
                         └─▶ invoke.py ──▶ scripts.py
```

A collaborator is looked up in the module that calls it, so a test patches `...macos_ax.<module>.<name>`: `capture._run_ax_snapshot` (capture flow), `foreground.capture_ax_snapshot` and `foreground.read_foreground_meta` (foreground probe). `subprocess.run` is the standard-library function, patched as `subprocess.run`.

Parent: [perception/_ARCH.md](../_ARCH.md) · Detailed design: [DESKTOP_SYSTEM.md](../../DESKTOP_SYSTEM.md)
