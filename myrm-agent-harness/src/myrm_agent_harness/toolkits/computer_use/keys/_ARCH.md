# keys/

## Overview
The one place where the key text of the vision `key` action is understood. `interpret_key(text, platform)` returns one canonical combination (a set of modifiers and one main key) or a refusal that carries its remedy; `exit_names(combo, platform)` gives the names of the platform's input layer for a combination, which each backend asks for itself. `admit_key(text, platform)` adds the platform's block list (`blocking.py`) and returns either the combination that may be sent or a `KeyRefusal`: the reply for the model, the audit decision and a reason that holds none of the key text. Every other key consumer (the approval preflight in `batch_processor/yolo.py`, the backends) works on the result and never parses key text itself.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Facade: `admit_key`, `KeyRefusal`, `interpret_key`, `exit_names`, `operator_rejection`, `KeyCombo`, `KeyRejection`, `RejectionKind` | ✅ |
| model.py | Core | `KeyCombo` (modifier set plus one main key, `spelling` in the fixed order meta, ctrl, alt, shift) and `KeyRejection` (kind `operator` / `system_key` / `invalid`, message, remedy, `reply()` in the model-facing `Error:` / `Safety:` plus `[REMEDY_HINT: ...]` form) | ✅ |
| vocabulary.py | Core | The closed vocabulary: modifier and key aliases (xdotool keysym spelling first, the names the other platforms use second), the exit of every canonical key on each platform (`Exits`, the plus key included) and `exit_names`, a combination as the names of one platform's input layer (the backends take the modifiers of their pointer actions from the same `MODIFIER_EXITS`), the printable operators that are never key names, and the system action keys (power, sleep, logout, `XF86*` outside the kept volume / media / browser keys, `Terminate_Server`, `Switch_VT_n`) | ✅ |
| grammar.py | Core | Key text to parts: bounded length, printable ASCII only, `+` as the only joiner (a trailing `++` is a literal plus), at most five parts; the lone-operator refusal (`operator_rejection`, platform free, shared with the approval preflight) | ✅ |
| blocking.py | Core | `BLOCKED_COMBINATIONS`: one table of canonical chords per platform (lock, log out, force-quit, empty the Trash or delete past it, close the window in front, and the system's own dialogs and consoles: `ctrl+alt+delete` and `ctrl+alt+backspace` everywhere; `meta+l` on Windows and Linux only; `ctrl+alt+l` and `ctrl+alt+F1` to `F12` on Linux only), and `blocked_combination`, which matches by containment: an entry blocks every combination with its main key and all its modifiers | ✅ |
| admission.py | Core | `admit_key`: `interpret_key`, then the block list; a combination that may be sent comes back as it is, anything else as a `KeyRefusal` (reply, `DESKTOP_KEY_BLOCKED` for a block-list chord or a system action key, `DESKTOP_KEY_REJECTED` for text that is no key, and a reason of a closed phrase or the table entry) | ✅ |
| interpreter.py | Core | `interpret_key` (parts to combination, the refusals that name what to send instead: whitespace sequences, hyphenated combinations, numeric keycodes, shifted symbols, unknown names) | ✅ |

## Key Design Decisions

1. **One reading of key text**: the entry interprets once; `ComputerSession.key_press` and the backends receive the canonical `KeyCombo` and spell it in their platform's own names (`exit_names`), a Linux combination as one xdotool argument so that its keys go down together. A spelling the model uses on one platform (`Return`, `Prior`, `cmd+q`, `Super_L`) reads the same on every platform.
2. **Closed vocabulary**: a name outside it is refused with the spellings that exist, never handed to a backend that would answer with a `KeyError` (macOS), ignore it silently (Windows pyautogui, xdotool exit 0) or press something else. Every canonical key has an exit on the platform it is rendered for; a key a platform does not have (the media and browser keys on macOS) is refused for that platform only. The names are asserted against the real key table of each platform (`tests/toolkits/computer_use/test_key_vocabulary_tables.py`, `test_linux_real_x11.py`).
3. **Case**: `Ctrl+C` and `cmd+Q` are the shortcuts the model means, so a capital beside a modifier is the letter; a lone capital letter is shift plus the letter.
4. **Refusal kinds**: `operator` and `system_key` are safety refusals (`Safety:`), `invalid` is a usage error (`Error:`); the wording of the operator refusal is the one models already receive.
5. **Block list by containment**: one more modifier never gets past an entry (`cmd+option+shift+backspace` is `cmd+shift+backspace` plus Alt), so a table lists the shortest chord. Quitting an application (`cmd+q`, `ctrl+q`) is not on it. A system action key is refused by the vocabulary, not listed again.
6. **Audit**: a refusal carries the decision to record, `DESKTOP_KEY_BLOCKED` (counted as a policy denial) or `DESKTOP_KEY_REJECTED`, and a reason that names the class of refusal or the table entry; the key text, which the model wrote, is never in it. The entry in `desktop_session/vision.py` records it.
7. **Out of scope here**: how a backend delivers the names (`backends/`: hotkey or press on macOS and Windows, one `xdotool key` argument on Linux).

## Dependencies

- `toolkits/code_execution/platform.py::OSType` (POS: the platform literal, imported for typing only)
- `computer_use/types.py::ModifierKey` (POS: the modifier names)
- Used by `desktop_session/vision.py::desktop_vision_action`, `backends/*/backend.py` (`exit_names`, `MODIFIER_EXITS`), `agent/middlewares/approval/batch_processor/yolo.py::operator_as_key_deny_message`

## Architecture Overview

Detailed design: [DESKTOP_SYSTEM.md](../DESKTOP_SYSTEM.md)
