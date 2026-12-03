"""@input: pathlib (stdlib), tests.support.tool_order_probe (BASH_STEP_KEY)
@output: DELEGATE_TOOL, WORKER_TYPE, AGENT_SYSTEM_PROMPT, worker_types, chore_prompt
@pos: [T] the delegation turn the queue E2E nodes share: the chore worker type a chat holds (it runs one shell step), the agent that hands every chore to one, and the message that asks for one ``delegate_task_tool`` call per chore.
"""

from __future__ import annotations

from pathlib import Path

from tests.support.tool_order_probe import BASH_STEP_KEY, DELEGATE_STEP_KEY

DELEGATE_TOOL = DELEGATE_STEP_KEY
WORKER_TYPE = "chore_worker"

_NUMBER_WORDS = {8: "eight", 12: "twelve"}

AGENT_SYSTEM_PROMPT = (
    f"You hand chores to workers with {DELEGATE_TOOL} and never run a command yourself. When the user lists several chores, make one call "
    "per chore, all in the same response; never wait for one result before the next call and never combine chores into one call."
)
_WORKER_SYSTEM_PROMPT = (
    f"You run the command your objective gives you, exactly as written, with {BASH_STEP_KEY}, then say that it finished. "
    "You never run anything else."
)


def worker_types() -> dict[str, object]:
    """The subagent type the chat holds, in the shape the page's agent panel stores it: it runs the shell step its objective names."""
    return {
        WORKER_TYPE: {
            "display_name": "Chore worker",
            "system_prompt": _WORKER_SYSTEM_PROMPT,
            "tools": [BASH_STEP_KEY],
        }
    }


def chore_prompt(script: Path, letters: str, *, wait: bool = True) -> str:
    """The message that asks for one delegation per letter, all in one response; each worker runs ``script`` with its letter.

    ``wait`` false asks for detached delegations: a call returns a receipt at once and its worker goes on in the background.
    """
    calls = "\n".join(
        f"{number}. {DELEGATE_TOOL}: mode single, agent_type {WORKER_TYPE}, wait {str(wait).lower()}, "
        f"objective 'Run python3 {script} {letter}'"
        for number, letter in enumerate(letters, start=1)
    )
    return (
        f"Make these {_NUMBER_WORDS[len(letters)]} calls in your next response, all in the same response and in this order "
        f"(the manager runs them side by side):\n{calls}"
    )
