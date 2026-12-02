# ptc_script/

## Overview

The static reading of a PTC script: Python source that calls MCP skill functions. Before such a script runs, the approval stages need the set of tools it can reach and, where the code writes them as literals, the arguments of each call; after approval, the bash tool gives the same set to the script's IPC server, which refuses every other tool.

A script is read only when it is pure. Purity is a whitelist, not a search for dangerous code: every name, import and attribute in the script must be one `vocabulary.py` names, so a script can touch nothing but the skill functions its imports reach and the plain computation around them. Aliasing a function (`f = open`), reaching one through a module (`json.codecs.sys`), `getattr`, `import *`, a bare module passed on, a double-underscore attribute, a frame or event-loop attribute: none of these is in the vocabulary, so the script is not read and goes the full approval flow where a person reads its code. A rare harmless name left out costs one approval, never a wrong decision.

Reading result: `PtcScript.tools` are the `(skill, function)` pairs the imports reach, used or not (the allowlist entry and the server's scope cover all of them); `PtcScript.calls` are the call sites with keyword arguments written as literals (the path preview and the approval card), at most `MAX_TOOL_CALL_SITES`. A script that reaches no skill function is not read.

Residual: `str.format` and `str.format_map` are allowed, and a format string may name attributes (`"{0.gi_frame}"`), so a script can read the text form of an object's internals into its own output. It cannot call or write anything through that.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Facade: `extract_ptc_script`, `PtcScript`, `PtcCall`, `PTCArgumentValue`, `MAX_TOOL_CALL_SITES`. | ✅ |
| `reader.py` | Core | `extract_ptc_script(command)`: the Python the bash tool runs, parsed, its bindings collected flow-insensitively (a name with two meanings is not read), then every name and attribute checked against the vocabulary. Skill modules are reached by `from <skill> import f`, `from skills.<skill> import f`, `import skills.<skill> as m` and `import skills.<skill>` (the forms the bash tool runs as a skill script); a module name is only ever dotted into. The tool name a script's identifier stands for drops one leading `_` (`_read_file` is `read_file`). | ✅ |
| `vocabulary.py` | Core | `SAFE_BUILTINS` (no `open`, `eval`, `getattr`, `type`, `__import__`), `MODULE_ATTRIBUTES` per standard-library module (`asyncio` offers `run`, `gather`, `sleep`, `wait_for`, `timeout` and the lock types, never a loop, task or subprocess function), `VALUE_ATTRIBUTES` (the public methods of the value types plus the members of the objects those modules hand out), `MAX_TOOL_CALL_SITES`. | ✅ |

## Key Dependencies

- `toolkits/code_execution/python_program.py` (`extract_python_from_bash`), `utils/python_parse.py` (`PYTHON_PARSE_ERRORS`, `PYTHON_LITERAL_ERRORS`)
- Read by `agent/middlewares/approval/script_reading.py` (the approval stages and the cron policy), `agent/middlewares/approval/script_card.py` (`MAX_TOOL_CALL_SITES`: a count of call sites at the cap is a lower bound) and `agent/meta_tools/bash/_executor/prepare_mixin.py` (the IPC server's scope)
