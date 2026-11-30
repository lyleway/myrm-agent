"""Kanban tasks that run on an external agent instead of a Myrm worker agent.

[OUTPUT]
- run_on_external_agent: the run of one task on its external agent, and what it means for the task

[POS]
The external half of the task runner. ``run`` is the run itself; ``gate`` (the saved policy), ``fold`` (the turn's events),
``permissions`` (a request nobody answers), ``outcome`` (the result and the reasons a task is held for the user) and
``prompt`` (how the agent is told to finish) are its parts, each of which a test pins on its own.
"""

from app.services.kanban.task_runner.external.run import run_on_external_agent

__all__ = ["run_on_external_agent"]
