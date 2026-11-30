# path_floor/

## Overview

The runtime path floor of PTC tool calls. A script's call to an MCP tool names its files in parameters of any shape, and the host cannot know what the server opens, so the MCP IPC server judges every text of the parameters that is, or looks like, a path before it forwards the call. The floor refuses what no approval may allow: a forbidden zone, a protected instruction or git hook file, a device, pipe or socket, a network share or device-namespace spelling, a `file:` URL whose reading is ambiguous, a call too large to check. Every other path goes through to the server. Design and rationale: [../SECURITY_SYSTEM.md](../SECURITY_SYSTEM.md) (design decision 15 of the path policy).

One text passes four steps, in this order:

1. `file_url.normalize_path_text`: the one spelling every text is read in (stripped; a `file:` URL in its one canonical form read as the path it names, every other form refused).
2. `candidates.candidate_texts`: which texts are judged (the values under a path key, then every other string that looks like a path).
3. `floor.path_floor_refusal`: for each candidate, the spelling prechecks, the physical and the lexical reading, the special-file check, the fold of a reading too deep to check whole, the call budget, then `check_path_policy` as a write.
4. A DENY, or an ASK that only a human may answer (`is_human_only`), refuses the call with fixed text; any other verdict lets the path through.

The verdict is the engine's own, in its strictest mode: the policy is the run's with its access roots dropped and directory grants allowed, so no grant widens what a script may reach and no zone but the forbidden ones refuses. Counters per decision the floor takes on its own are recorded under `security_floor_hits_total` (`FloorHit` in `observability/metrics/security_metrics.py`).

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Facade of the floor: `path_floor_refusal`, `CALL_BUDGET`, `READING_COST`. | ✅ |
| `floor.py` | Core | `path_floor_refusal(params, policy, workspace_root)`: the message refusing a call, or `None`. Per candidate text: spelling prechecks decided on the text alone (network share, device namespace, NUL byte or lone surrogate); the physical reading (`opened_path`: links followed) for text up to `MAX_PATH_LENGTH` and the lexical reading (`lexical_reading(spelled_path)`: separators and dots read, no link followed); the special-file check on both (`is_special_file`; the lexical one follows links); a reading too long or deep to check whole is folded; each reading sent costs `READING_COST` plus the segments it resolves to against `CALL_BUDGET` (keyed and unkeyed texts alike); the verdict is `check_path_policy(..., require_write=True)` over the floor policy. Refusal text is fixed or names a path cut at 300 characters. | ✅ |
| `candidates.py` | Core | `candidate_texts(params)`: the values under the file tools' path keys and `MCP_EXTRA_PATH_KEYS` (`destination`, `output_path`) always count; every other string at any depth (and the keys of nested objects, which may be file names) counts when it starts like a path (root, home, drive, backslash), holds a `..` segment, or has no whitespace and holds a segment spelled as a protected name; several lines or a code fence is content. The walk keeps its own stack and stops at `MAX_LEAVES` strings (`TooManyLeavesError`). Each distinct text once. | ✅ |
| `file_url.py` | Core | `normalize_path_text(text)`: a plain text is stripped; a text starting `file:` once the URL parser's preprocessing is done is a URL and is accepted only as `file:///absolute/path`, `file:/absolute/path` or `file://localhost/absolute/path`, with no backslash, control character, query, fragment, brace, bracket, ambiguous escape, non-UTF-8 escape or edge whitespace, and read as the path it names; every other form is a `FileUrlRefusal` with the kind it is counted under, never rewritten. `file:` followed by a space is prose unless a `..` segment follows a separator. | ✅ |
| `fold.py` | Core | The bounded readings: `lexical_reading` (leading `..` clamped to 40), `count_segments`, `needs_fold`, `fold_head` (the deepest forbidden zone's depth, at least 24) and `fold_path` (the head, every protected name where it stands, the last 16 segments, `_` for each run dropped; `None` when even that exceeds `MAX_PATH_SEGMENTS`). Block-wise string work: a 10 MiB text is never split into a list. | ✅ |
| `literals.py` | Core | `PROTECTED_LITERAL_SEGMENTS`: the glob-free segments of the protected instruction and git metadata patterns, derived from them; `PROTECTED_LITERAL_SEGMENT` finds one in any case; `has_protected_literal(text)`. | ✅ |

## Key Dependencies

- `agent/security/checks.py` (`check_path_policy`, `zone_real_path`), `agent/security/approval_reason.py` (`is_human_only`), `agent/security/path_security.py` (path predicates and `opened_path`, `spelled_path`)
- `core/security/tool_registry/file_args.py` (`host_file_paths`)
- Called by `agent/skills/mcp/ipc_request_policy.py` (`path_policy_error`)
