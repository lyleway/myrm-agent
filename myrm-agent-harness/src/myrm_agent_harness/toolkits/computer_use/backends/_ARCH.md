# backends/

## Overview
Platform-specific implementations of the ComputerBackend protocol. Provides macOS, Windows, and Linux desktop automation backends.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Computer use backends — re-exports ComputerBackend protocol. | — |
| protocols.py | Core | ComputerBackend protocol — abstract interface for platform backends; `key` takes the canonical `KeyCombo`, which each backend spells in its own key names (`keys.exit_names`). | ✅ |
| factory.py | Core | `create_native_backend`: the ComputerBackend of the host OS (macOS / Windows / Linux), never wrapped; the backend a desktop session holds. `backend_key_platform`: the platform whose key names a backend takes, which the entry interprets key text against, read from the backend's own class. | ✅ |
| macos/ | Package | macOS backend — Quartz CGEvent input, `screencapture` capture, clipboard-paste typing, TCC permission probes — see [macos/_ARCH.md](macos/_ARCH.md) | — |
| linux/ | Package | Linux X11 backend — xdotool + scrot, shell-free runner, ASCII-typing / clipboard-paste text input, environment probes — see [linux/_ARCH.md](linux/_ARCH.md) | — |
| windows/ | Package | Windows backend — mss + pyautogui + SendInput Unicode typing — see [windows/_ARCH.md](windows/_ARCH.md) | — |

Desktop backends cover macOS / Windows / Linux only.

## Backend Selection (factory.py, session.py)

`factory.py::create_native_backend` maps the host OS to its native backend. Both session factories hold it as is: the semantic desktop session (`create_desktop_session`) and the plain computer session of the permission probes (`create_computer_session`, `session.py`).

```
create_native_backend() ──→ NativeBackend (macOS: Quartz CGEvent / Windows: pyautogui / Linux: xdotool)
```

A session must hold the native backend itself, not a wrapper around it: the accessibility capture, the foreground identity, the sensitive-application guards and the key interpretation (`backend_key_platform`) route on the backend's own class (`type(backend).__name__`), so a wrapper would read as an unsupported platform.

## Key Dependencies

- `mss` (Windows screenshot capture)
- `pyobjc-framework-Quartz` (macOS input simulation — native CGEvent, avoids rubicon-objc arm64 bug)
- `pyautogui` (Windows input simulation — native fallback)
- `xdotool` (Linux key and mouse input, active window)
- `scrot` or `gnome-screenshot` (Linux screen capture)
- `xclip` (Linux clipboard paste for text containing non-ASCII characters)
- `x11-utils` — `xprop` and `xdpyinfo` (Linux foreground window class and screen size)
- `computer_use.capture_probe` + Pillow (optional decode) when `probe_capture=True`

## check_permissions() Protocol

All backends implement `check_permissions(*, probe_capture: bool = False) -> PermissionStatus`.

- **Default (`probe_capture=False`)**: OS grant signals only (`accessibility`, `screen_recording`).
  `screen_recording_capturable` stays `None`. `all_granted` ignores capturable.
- **`probe_capture=True`**: After grants, take a short capture sample and set
  `screen_recording_capturable` via shared `computer_use/capture_probe.py`
  (`png_bytes_look_capturable`). Doctor and FE Recheck use this path.
  `PermissionStatus.capture_ready` is True only when grants OK **and** capturable is True.
- Missing Pillow → capturable False (cannot verify; never fake ready).

| Platform | Accessibility Check | Screen Recording Check | Capture sample (when probing) |
|----------|-------------------|----------------------|-------------------------------|
| **macOS** | `AXIsProcessTrusted()` via ctypes **+ osascript** frontmost-process capability probe (osascript is a separate TCC binary) | `CGPreflightScreenCaptureAccess` via ctypes | `screencapture` PNG → luminance gate |
| **Windows** | Always granted (no TCC) | Always granted (no TCC) | mss/GDI PNG → luminance gate; deeplinks are OS/docs URLs only |
| **Linux** | Always granted (no per-app TCC) | Always granted | scrot/gnome-screenshot PNG → luminance gate |

macOS returns `settings_deeplinks` with `x-apple.systempreferences:` URLs for System Settings → Privacy & Security.
