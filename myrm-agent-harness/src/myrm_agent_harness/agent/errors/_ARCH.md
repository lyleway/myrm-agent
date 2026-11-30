# errors/

## Overview
Agent execution errors with unified diagnostics.

Detailed design: [ERROR_SYSTEM.md](ERROR_SYSTEM.md)

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Agent execution errors with unified diagnostics. | — |
| agent_errors.py | Core | Agent execution errors (AgentBusyError, ToolStuckException, RunawayCircuitBreakException for unattended circuit breaking). `ToolStuckException.interrupt_payload` builds the interrupt value of a loop guard pause; `TOOL_STUCK_ACTION_TYPE` is the `action_type` hosts match on to tell that pause from an approval. | ✅ |
| tool_error_category.py | Core | Re-export of `ToolErrorCategory`, a `str` enum whose values are frontend i18n keys. A `ToolError` can still declare a plain string outside it (`version_conflict`, `masked_writeback`), which the front end has no label for. | ✅ |
| fault_side.py | Core | Deterministic fault-side attribution (MODEL/HARNESS_*/ENV/GRADER/OWNER/UNKNOWN). Pure rules — no LLM calls, no prompt tokens. LLM errors classify via ErrorKind with diagnostic error_type fallback; tool errors classify via ToolErrorCategory. **The tables hold enum *values*, so callers must pass `member.value`, never `str(member)`** — these are plain `str`-mixin enums and do not override `__str__`, so `str(ToolErrorCategory.ESTOP)` yields `'ToolErrorCategory.ESTOP'` and silently abstains to UNKNOWN. **Every enum member must be mapped**: the parametrized guard in `tests/agent/errors/test_fault_side.py::TestEnumCoverageGuard` fails loudly when a new member lands unmapped. The only members that abstain on purpose are `user_declined` and `approval_timeout` (a person saying no, or nobody answering, is nobody's fault); the guard lists them by name. Consumed by stream_executor/event_handlers/agent_runtime error events and trace_builder. | ✅ |

| Submodule | Description |
|-----------|-------------|
| diagnostics/ | Error diagnostics component. Provides LLM error classification, context extraction, and structured d |
