# keys/

## Overview
The one place where the key text of the vision `key` action is understood. `interpret_key(text, platform)` returns one canonical combination (a set of modifiers and one main key) or a refusal that carries its remedy; `render_for_backend(combo, platform)` spells the combination in the names the platform's backend takes. Every other key consumer (the blocked-combination table in `safety.py`, the approval preflight in `batch_processor/yolo.py`, the backends) works on the result and never parses key text itself.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Facade: `interpret_key`, `render_for_backend`, `operator_rejection`, `KeyCombo`, `KeyRejection`, `RejectionKind` | ✅ |
| model.py | Core | `KeyCombo` (modifier set plus one main key, `spelling` in the fixed order meta, ctrl, alt, shift) and `KeyRejection` (kind `operator` / `system_key` / `invalid`, message, remedy, `reply()` in the model-facing `Error:` / `Safety:` plus `[REMEDY_HINT: ...]` form) | ✅ |
| vocabulary.py | Core | The closed vocabulary: modifier and key aliases (xdotool keysym spelling first, the names the other platforms use second), the exit of every canonical key on each platform (`Exits`), the printable operators that are never key names, and the system action keys (power, sleep, logout, `XF86*` outside the kept volume / media / browser keys, `Terminate_Server`, `Switch_VT_n`) | ✅ |
| grammar.py | Core | Key text to parts: bounded length, printable ASCII only, `+` as the only joiner (a trailing `++` is a literal plus), at most five parts; the lone-operator refusal (`operator_rejection`, platform free, shared with the approval preflight) | ✅ |
| interpreter.py | Core | `interpret_key` (parts to combination, the refusals that name what to send instead: whitespace sequences, hyphenated combinations, numeric keycodes, shifted symbols, the plus key, unknown names) and `render_for_backend` | ✅ |

## Key Design Decisions

1. **One reading of key text**: the entry interprets once; `ComputerSession.key_press` and the backends receive an already spelled string. A spelling the model uses on one platform (`Return`, `Prior`, `cmd+q`, `Super_L`) reads the same on every platform.
2. **Closed vocabulary**: a name outside it is refused with the spellings that exist, never handed to a backend that would answer with a `KeyError` (macOS), ignore it silently (Windows pyautogui, xdotool exit 0) or press something else. Every canonical key has an exit on the platform it is rendered for; a key a platform does not have (the media and browser keys on macOS) is refused for that platform only. The names are asserted against the real key table of each platform (`tests/toolkits/computer_use/test_key_vocabulary_tables.py`, `test_linux_real_x11.py`).
3. **Case**: `Ctrl+C` and `cmd+Q` are the shortcuts the model means, so a capital beside a modifier is the letter; a lone capital letter is shift plus the letter.
4. **Refusal kinds**: `operator` and `system_key` are safety refusals (`Safety:`), `invalid` is a usage error (`Error:`); the wording of the operator refusal is the one models already receive.
5. **Out of scope here**: which combinations are blocked (`safety.py`) and how a backend delivers a combination (`backends/`).

## Dependencies

- `toolkits/code_execution/platform.py::OSType` (POS: the platform literal, imported for typing only)
- `computer_use/types.py::ModifierKey` (POS: the modifier names)
- Used by `desktop_session/vision.py::desktop_vision_action`, `safety.py::is_blocked_key_combo`, `agent/middlewares/approval/batch_processor/yolo.py::operator_as_key_deny_message`

## Architecture Overview

Detailed design: [DESKTOP_SYSTEM.md](../DESKTOP_SYSTEM.md)
