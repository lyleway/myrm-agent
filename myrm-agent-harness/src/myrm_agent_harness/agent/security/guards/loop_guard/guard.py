"""LoopGuard — unified inefficiency detection for Agent sessions.

Detects five categories of low-efficiency patterns and provides
context-aware, priority-sorted suggestions to help the LLM self-correct:

1. **Repetition** — same tool + same args called N consecutive times
2. **Ping-pong** — two tools alternating A->B->A->B with same args for M cycles
3. **No-progress** — same tool returning identical results N times
4. **Divergence** — rapid tool-group switching (4+ groups) with high failure rate,
   adaptive threshold based on agent phase (Exploration 60% / Execution 30% / Recovery 15%)
5. **Output diminishing** — LLM output tokens consistently low across consecutive rounds,
   indicating the model has little substantive work left

Iteration budget:
- The run's round budget sets two nudges (warn / critical, via ``_configure_budget``)
  that ask the model to wrap up as its rounds run out.  A round is one model
  response, however many tool calls it issues (``pre_check(round_id=...)``).
  Ending the run is the graph's step limit, never this guard.

Response levels:
- WARN (streak 3-4): append warning + smart suggestion to ToolMessage
- BREAK (streak 5+): block execution entirely (prevent resource waste)
- Severity: WARNING (3-5x) -> ERROR (6-9x) -> CRITICAL (10+x)

[INPUT]
- types (POS: core types for loop detection)
- suggestions (POS: context-aware suggestion generation)
- detectors (POS: detection algorithm mixin)
- stats (POS: optional persistent statistics, lazy import)

[OUTPUT]
- LoopGuard: session-scoped detector with BREAK/WARN/ALLOW verdicts,
  loop pattern metadata, smart suggestions, metrics, quality feedback,
  sandbox_boundary_triggered flag for Goal HITL escalation, and
  reset(preserve_call_window=True) for HITL resume CallRecord retention

[POS]
Session-level safety guard integrated into tool_interceptor_middleware.
Pre-call: detect loops (incl. output diminishing) and optionally BREAK execution.
Post-call: record results for no-progress detection and suggestion tracking.
Exposes sandbox_boundary_triggered for continuation guard chain HITL escalation.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import deque

from .detectors import LoopDetectorMixin
from .suggestions import evaluate_success_level
from .types import (
    ITERATION_BUDGET_KIND,
    VERDICT_ALLOW,
    AgentPhase,
    CallRecord,
    LoopAction,
    LoopGuardMetrics,
    LoopKind,
    LoopVerdict,
    SuccessLevel,
)

try:
    from .stats import LoopGuardStatsDB
except ImportError:
    LoopGuardStatsDB = None  # type: ignore[assignment, misc]

# Rounds a run is given when nothing says otherwise.
DEFAULT_ROUND_BUDGET = 50

# How far the iteration budget nudges have got: none, warn given, critical given.
_NUDGED_WARN = 1
_NUDGED_CRITICAL = 2


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


def _compact_arg_value(val: object) -> object:
    """Compact large string values into a deterministic preview to optimize hashing throughput."""
    if isinstance(val, str) and len(val) > 1024:
        return f"__STR_DIGEST__({len(val)}:{val[:512]}:{val[-512:]})"
    if isinstance(val, dict):
        return {k: _compact_arg_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_compact_arg_value(v) for v in val]
    return val


def _stable_hash(obj: object) -> str:
    """Deterministic hash of a JSON-serialisable object (truncated to 16 hex chars).

    For large string values (>1KB), uses a two-stage head/tail/length digest to minimize
    JSON serialization and hashing latency while preserving uniqueness.
    """
    compacted = _compact_arg_value(obj)
    raw = json.dumps(compacted, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _result_hash(tool_name: str, result_text: str) -> str:
    """SHA-256 of tool_name + result content (first 4096 chars)."""
    payload = f"{tool_name}:{result_text[:4096]}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


_LINE_NUM_RE = re.compile(r"\bline\s+\d+\b", re.IGNORECASE)
_ABS_PATH_RE = re.compile(r"(?:/[\w./-]+|[A-Z]:\\[\w.\\-]+)")
_WS_RE = re.compile(r"\s+")


def _normalise_error_signature(result_text: str) -> str:
    """Derive a stable error signature from tool result text.

    Strips variable parts (line numbers, absolute paths, extra whitespace)
    so that ``SyntaxError: unexpected character (line 32)`` and
    ``SyntaxError: unexpected character (line 42)`` produce the same key.
    Only the first ``ToolExecutionError:`` line is used.
    """
    for line in result_text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("ToolExecutionError:"):
            core = stripped[len("ToolExecutionError:") :].strip()
            break
    else:
        core = result_text[:200]

    core = _LINE_NUM_RE.sub("line N", core)
    core = _ABS_PATH_RE.sub("<path>", core)
    core = _WS_RE.sub(" ", core).strip().lower()
    return core[:120]


# ---------------------------------------------------------------------------
# LoopGuard
# ---------------------------------------------------------------------------


class LoopGuard(LoopDetectorMixin):
    """Session-scoped inefficiency detector with smart suggestions.

    Parameters
    ----------
    window_size:
        How many recent calls to keep in the sliding window.
    warn_threshold:
        Consecutive identical calls to trigger WARN.
    break_threshold:
        Consecutive identical calls to trigger BREAK (block execution).
    ping_pong_cycles:
        Number of A->B alternation cycles to flag as ping-pong.
    no_progress_threshold:
        Consecutive calls with identical results to flag as no-progress.
    divergence_threshold:
        Number of calls to examine for divergence detection.
    diminishing_threshold:
        Output tokens below this value are considered "very brief".
    diminishing_warn_streak:
        Consecutive brief outputs to trigger WARN.
    diminishing_break_streak:
        Consecutive brief outputs to trigger BREAK.
    error_signature_threshold:
        Cross-tool same-error repetitions before ToolStuckException.
    round_budget:
        Model rounds the run may take; used to derive the iteration budget
        nudges (warn / critical) via ``_configure_budget``.
    poll_tools:
        Tool names with relaxed thresholds (2x normal).
    stats_db:
        Optional persistent statistics database.
    enable_stats:
        Whether to enable persistent statistics collection.
    """

    def __init__(
        self,
        *,
        window_size: int = 20,
        warn_threshold: int = 3,
        break_threshold: int = 5,
        ping_pong_cycles: int = 3,
        no_progress_threshold: int = 4,
        divergence_threshold: int = 6,
        diminishing_threshold: int = 500,
        diminishing_warn_streak: int = 2,
        diminishing_break_streak: int = 3,
        error_signature_threshold: int = 5,
        round_budget: int = DEFAULT_ROUND_BUDGET,
        poll_tools: frozenset[str] = frozenset(),
        stats_db: LoopGuardStatsDB | None = None,
        enable_stats: bool = False,
        unattended_mode: bool = False,
        unattended_runaway_threshold: int = 3,
    ) -> None:
        self._window: deque[CallRecord] = deque(maxlen=window_size)
        self._warn_threshold = warn_threshold
        self._break_threshold = break_threshold
        self._pp_cycles = ping_pong_cycles
        self._np_threshold = no_progress_threshold
        self._div_threshold = divergence_threshold
        self._dim_threshold = diminishing_threshold
        self._dim_warn_streak = diminishing_warn_streak
        self._dim_break_streak = diminishing_break_streak
        self._error_sig_threshold = error_signature_threshold
        self._unattended_mode = unattended_mode
        self._unattended_runaway_threshold = unattended_runaway_threshold
        self._poll_tools = poll_tools
        self._metrics = LoopGuardMetrics()
        self._last_warning_tool: str | None = None
        self._last_warning_args_hash: str | None = None
        self._pending_follow_check: bool = False
        self._current_phase: AgentPhase = AgentPhase.EXPLORATION
        self._last_suggestion_key: str | None = None
        self._last_detection_kind: LoopKind | None = None
        self._output_history: deque[int] = deque(maxlen=window_size)
        self._last_recorded_call_index: int = -1
        self._error_signatures: dict[str, int] = {}
        self._rounds: int = 0
        self._round_id: str | None = None
        self._nudged: int = 0
        self._sandbox_boundary_flag: bool = False
        self._stats_db = stats_db if enable_stats else None
        if enable_stats and stats_db is None and LoopGuardStatsDB is not None:
            self._stats_db = LoopGuardStatsDB()

        self._configure_budget(round_budget)

    def _configure_budget(self, round_budget: int) -> None:
        """Compute the nudge rounds from the run's round budget.

        Guarantees the strict ordering ``warn < critical < round_budget``
        even for very small budgets.
        """
        self._round_budget = max(round_budget, 1)
        self._budget_critical = min(max(self._round_budget * 9 // 10, 2), self._round_budget - 1)
        self._budget_warn = min(max(self._round_budget * 7 // 10, 1), self._budget_critical - 1)

    @property
    def unattended_mode(self) -> bool:
        """Whether this loop guard instance operates under unattended background mode."""
        return self._unattended_mode

    @unattended_mode.setter
    def unattended_mode(self, value: bool) -> None:
        self._unattended_mode = bool(value)

    def _thresholds(self, tool_name: str, args: dict[str, object] | None = None) -> tuple[int, int]:
        """Return (warn, break) thresholds, relaxed 2x for poll/idempotent tools."""
        from myrm_agent_harness.agent.security.tool_registry import (
            resolve_safety_metadata,
        )

        is_idempotent = False

        safety_meta = resolve_safety_metadata(tool_name)
        if safety_meta.is_idempotent:
            is_idempotent = True

        if not is_idempotent and tool_name == "bash_code_execute_tool" and args:
            command = str(args.get("command", "")).strip()
            if command.startswith(("ls ", "cat ", "grep ", "find ", "pwd", "echo ", "head ", "tail ")):
                is_idempotent = True

        if tool_name in self._poll_tools or is_idempotent:
            return self._warn_threshold * 2, self._break_threshold * 2
        return self._warn_threshold, self._break_threshold

    def feed_output_tokens(self, call_index: int, tokens: int, *, has_tool_call: bool = False) -> None:
        """Record LLM output token count for diminishing returns detection.

        When ``has_tool_call`` is True the tokens are *not* appended to
        ``_output_history`` because short completion tokens are **normal**
        when the LLM emits a tool call (the bulk of the output is the
        structured function invocation, not free-form text).  Only
        text-only LLM rounds feed the diminishing-output detector.
        """
        if call_index <= self._last_recorded_call_index:
            return
        self._last_recorded_call_index = call_index
        if not has_tool_call:
            self._output_history.append(tokens)

    def pre_check(self, tool_name: str, args: dict[str, object], *, round_id: str | None = None) -> LoopVerdict:
        """Check for inefficiency patterns before executing a tool call.

        ``round_id`` names the model response that issued the call: calls sharing it are one
        round of the run's budget.  Without it every call counts as a round of its own.
        """
        self._metrics.total_calls += 1
        if round_id is None or round_id != self._round_id:
            self._rounds += 1
        self._round_id = round_id
        args_hash = _stable_hash(args)

        if self._last_warning_tool is not None:
            param_changed = tool_name == self._last_warning_tool and self._last_warning_args_hash != args_hash
            if param_changed:
                self._metrics.suggestions_followed += 1
                self._pending_follow_check = True
            self._last_warning_tool = None
            self._last_warning_args_hash = None

        rec = CallRecord(tool_name=tool_name, args_hash=args_hash, args=args)
        self._window.append(rec)

        calls = list(self._window)
        if len(calls) < 2:
            return VERDICT_ALLOW

        verdict = self._check_repetition(calls, tool_name, args_hash)
        if verdict.action != LoopAction.ALLOW:
            return verdict

        verdict = self._check_ping_pong(calls)
        if verdict.action != LoopAction.ALLOW:
            return verdict

        verdict = self._check_no_progress_break(calls, tool_name)
        if verdict.action != LoopAction.ALLOW:
            return verdict

        verdict = self._check_divergence(calls)
        if verdict.action != LoopAction.ALLOW:
            return verdict

        verdict = self._check_consecutive_failures(calls)
        if verdict.action != LoopAction.ALLOW:
            return verdict

        verdict = self._check_round_budget()
        if verdict.action != LoopAction.ALLOW:
            return verdict

        return self._check_output_diminishing()

    def _check_round_budget(self) -> LoopVerdict:
        """Nudge the model to wrap up as its rounds run out.

        Each nudge is given once, to the first call that is free to carry it.  The run itself
        ends at the graph's step limit, which leaves the model its closing answer.
        """
        rounds, budget = self._rounds, self._round_budget
        used = f"{rounds * 100 // budget}% of your iteration budget ({rounds} of {budget} rounds)"
        if rounds >= self._budget_critical and self._nudged < _NUDGED_CRITICAL:
            self._nudged = _NUDGED_CRITICAL
            return LoopVerdict(
                action=LoopAction.WARN,
                reason=(
                    f"CRITICAL WARNING: You have used {used}. You are about to run out of "
                    f"resources. You MUST finalize your work and provide a "
                    f"final answer immediately."
                ),
                backoff_hint="Finalize work immediately. Stop exploring.",
                loop_kind=ITERATION_BUDGET_KIND,
            )
        if rounds >= self._budget_warn and self._nudged < _NUDGED_WARN:
            self._nudged = _NUDGED_WARN
            return LoopVerdict(
                action=LoopAction.WARN,
                reason=(
                    f"WARNING: You have used {used}. Please review your original goal, "
                    f"re-evaluate your priorities, and focus on completing "
                    f"the most critical remaining tasks."
                ),
                backoff_hint=(
                    "Review original goal and prioritize critical tasks. Avoid getting stuck in details. "
                    "If several rounds bring no new evidence, summarize what is verified and state what could not be found."
                ),
                loop_kind=ITERATION_BUDGET_KIND,
            )
        return VERDICT_ALLOW

    def latest_record(self) -> CallRecord | None:
        """The record the most recent ``pre_check`` opened.

        A caller that runs tool calls concurrently keeps this handle and gives it back to ``record_result``,
        because by the time a result arrives other calls have opened records after its own.
        """
        return self._window[-1] if self._window else None

    def recorded_calls(self) -> list[CallRecord]:
        """Snapshot of the recorded calls in the window, oldest first."""
        return list(self._window)

    def record_result(
        self,
        tool_name: str,
        args: dict[str, object],
        result_text: str,
        *,
        record: CallRecord | None = None,
        errored: bool = False,
    ) -> LoopVerdict:
        """Record a completed tool call and check for no-progress loops.

        ``record`` is the call the result belongs to (see ``latest_record``); without it the result goes to the
        latest record, which is right only when calls do not overlap. ``errored`` is the executor's error status
        for the call, which outranks whatever the result text says.
        """
        rec = record if record is not None else self.latest_record()
        if rec is None:
            return VERDICT_ALLOW

        rec.result_hash = _result_hash(tool_name, result_text)
        rec.result_content = result_text
        success_level = evaluate_success_level(tool_name, result_text, errored=errored)
        rec.success_level = success_level

        if self._pending_follow_check:
            self._metrics.effective_follows += success_level.weight
            if self._last_suggestion_key:
                self._metrics.update_suggestion_quality(self._last_suggestion_key, success_level)
                self._last_suggestion_key = None
        self._pending_follow_check = False

        if success_level == SuccessLevel.FAILURE:
            verdict = self._check_error_signature(tool_name, result_text)
            if verdict.action != LoopAction.ALLOW:
                return verdict

        return self._check_no_progress(self._window_through(rec), tool_name)

    def _window_through(self, rec: CallRecord) -> list[CallRecord]:
        """The window up to and including ``rec``: the detectors read the call that just finished as the last one."""
        calls = list(self._window)
        for index in range(len(calls) - 1, -1, -1):
            if calls[index] is rec:
                return calls[: index + 1]
        return [rec]

    def get_metrics(self) -> LoopGuardMetrics:
        """Get current detection metrics."""
        return self._metrics

    @property
    def last_detection_kind(self) -> str | None:
        """Most recent loop pattern kind recorded in this session."""
        return self._last_detection_kind.value if self._last_detection_kind else None

    def reset_metrics(self) -> None:
        """Reset metrics counters."""
        self._metrics = LoopGuardMetrics()

    @property
    def sandbox_boundary_triggered(self) -> bool:
        """True if the most recent detection was a sandbox boundary violation."""
        return self._last_detection_kind == LoopKind.ERROR_SIGNATURE and self._sandbox_boundary_flag

    def reset(
        self,
        *,
        preserve_error_signatures: bool = False,
        preserve_call_window: bool = False,
    ) -> None:
        """Clear per-run state; optionally keep error signatures or the call window."""
        if not preserve_call_window:
            self._window.clear()
        self._last_warning_tool = None
        self._last_warning_args_hash = None
        self._pending_follow_check = False
        self._current_phase = AgentPhase.EXPLORATION
        self._last_suggestion_key = None
        self._last_detection_kind = None
        self._output_history.clear()
        self._last_recorded_call_index = -1
        self._rounds = 0
        self._round_id = None
        self._nudged = 0
        self._sandbox_boundary_flag = False
        if not preserve_error_signatures:
            self._error_signatures.clear()
