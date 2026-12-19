"""[INPUT]
- langgraph.constants::TAG_NOSTREAM (POS: the tag LangGraph's messages stream leaves out)
- langchain_core.runnables::RunnableConfig / ensure_config (POS: the config of the run the caller executes in)
- langchain_core.runnables.config::merge_configs (POS: unions the tags and callbacks of two run configs)

[OUTPUT]
- internal_call_config: the surrounding run's config, tagged so its messages stream skips the call.

[POS]
Config for the model calls the agent makes for its own bookkeeping (summaries, archive checkpoints) from inside a run.
"""

from __future__ import annotations

from langchain_core.runnables import RunnableConfig, ensure_config
from langchain_core.runnables.config import merge_configs
from langgraph.constants import TAG_NOSTREAM


def internal_call_config() -> RunnableConfig:
    """The config of the run the call happens in, tagged so that run's messages stream skips the call.

    A model call made inside a run inherits the run's callbacks, and LangGraph's messages stream is one of them: it
    forwards every token of every model call under the run, so the text of a summary the agent writes for itself
    would reach the user as part of the answer. The tag cuts only that stream. Tracing, usage accounting and every
    other handler still see the call, because the run's own callbacks stay in the config.
    """
    return merge_configs(ensure_config(), {"tags": [TAG_NOSTREAM]})
