"""The variables the host owns: what a launch of a known agent sets last, whatever its configured environment says.

[INPUT]
- toolkits.acp.drivers.registry::command_driver (POS: The known agents and the lookups that find one by backend name or command)
- toolkits.acp.drivers.spec::InlineConfig (POS: The shape of a known agent's contract)

[OUTPUT]
- host_owned_env: The variables a launch of ``command`` sets last: the contract's fixed ones, and its inline configuration
  merged into the value the environment already holds for that variable.

[POS]
Applied by ``runtime._base.build_safe_env`` after the configured environment and the account's home, so a configured
value cannot switch off what the host relies on. An inline configuration is the one place a configured value is merged
rather than replaced: the keys the user wrote in it stay, and only the paths the host owns are set.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from myrm_agent_harness.toolkits.acp.drivers.registry import command_driver
from myrm_agent_harness.toolkits.acp.drivers.spec import InlineConfig


def host_owned_env(command: str | None, env: Mapping[str, str]) -> dict[str, str]:
    """The variables a launch of ``command`` sets last, given the environment ``env`` it would otherwise start with.

    Raises:
        ValueError: the inline configuration the environment holds is not a JSON object, so the host cannot write its
            settings into it without discarding what the user wrote.
    """
    spec = command_driver(command)
    if spec is None:
        return {}
    owned = dict(spec.host_env)
    if spec.inline_config is not None:
        owned[spec.inline_config.env] = _merged(env.get(spec.inline_config.env), spec.inline_config)
    return owned


def _merged(current: str | None, inline: InlineConfig) -> str:
    """``current`` (the configuration the user wrote, or nothing) with every path the host owns set to its value."""
    config = _config_object(current, inline.env)
    for path, value in inline.owned:
        holder = config
        for key in path[:-1]:
            child = holder.get(key)
            if not isinstance(child, dict):
                child = {}
                holder[key] = child
            holder = child
        holder[path[-1]] = json.loads(value)
    return json.dumps(config, separators=(",", ":"))


def _config_object(text: str | None, env: str) -> dict[str, object]:
    """``text`` parsed as a JSON object; an empty value is an empty object."""
    if text is None or not text.strip():
        return {}
    try:
        config: object = json.loads(text)
    except json.JSONDecodeError:
        config = None
    if not isinstance(config, dict):
        msg = f"{env} must hold a JSON object, so the settings of the host can be written into it"
        raise ValueError(msg)
    return config
