"""[INPUT]
- langgraph.constants::TAG_NOSTREAM (POS: the tag LangGraph's messages stream leaves out)
- langchain_core.runnables::RunnableConfig / ensure_config (POS: the config of the run the caller executes in)
- langchain_core.runnables.config::merge_configs / var_child_runnable_config (POS: unions the tags and callbacks of two run configs; holds the config model calls inherit)

[OUTPUT]
- internal_run_scope: runs the enclosed work, and every task it starts, with the surrounding run's config tagged so its messages stream skips the model calls.

[POS]
Scope for the work the agent does for its own bookkeeping from inside a run (context summaries, archive checkpoints, memory extraction from evicted tool results).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from langchain_core.runnables import ensure_config
from langchain_core.runnables.config import merge_configs, var_child_runnable_config
from langgraph.constants import TAG_NOSTREAM


@contextmanager
def internal_run_scope() -> Iterator[None]:
    """Keep the model calls the enclosed work makes, directly or from tasks it starts, out of the run's messages stream.

    A model call made inside a run inherits the run's callbacks, and LangGraph's messages stream is one of them: it
    forwards every token of every model call under the run, so the text of a summary, or the answer of a memory
    extraction (``[]`` when nothing is worth remembering), would reach the user as part of the answer. The tag cuts
    only that stream. Tracing, usage accounting and every other handler still see the call, because the run's own
    callbacks stay in the config.

    The scope sets the config model calls inherit, so it covers calls whatever code makes them, including callbacks
    the host injects that start model calls of their own; a task started inside keeps the config after the scope
    ends, which is what a background extraction needs.
    """
    token = var_child_runnable_config.set(merge_configs(ensure_config(), {"tags": [TAG_NOSTREAM]}))
    try:
        yield
    finally:
        var_child_runnable_config.reset(token)
