"""Architecture gate: a chat model that holds other chat models says so through ``WrapsChatModels``.

The context window of an agent decides how many external tool schemas it is given. A wrapper has no model name of its
own, so unless it declares the models behind it the window reads as unknown and the agent is planned for a default.
"""

from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

_HARNESS_SRC = Path(__file__).resolve().parents[2] / "src" / "myrm_agent_harness"
_MIXIN = "WrapsChatModels"
_BASE = "BaseChatModel"


def _base_names(node: ast.ClassDef) -> set[str]:
    return {
        base.id if isinstance(base, ast.Name) else base.attr
        for base in node.bases
        if isinstance(base, (ast.Name, ast.Attribute))
    }


def _holds_chat_models(node: ast.ClassDef) -> bool:
    """True when a field of the class, or an attribute its methods set, is annotated with a chat model type."""
    return any(isinstance(child, ast.AnnAssign) and _BASE in ast.unparse(child.annotation) for child in ast.walk(node))


@cache
def _wrappers() -> dict[str, set[str]]:
    """Every chat model class that holds chat models, with its base class names."""
    found: dict[str, set[str]] = {}
    for path in sorted(_HARNESS_SRC.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if _BASE not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ClassDef) and _BASE in _base_names(node) and _holds_chat_models(node):
                found[f"{path.relative_to(_HARNESS_SRC)}::{node.name}"] = _base_names(node)
    return found


def test_the_known_wrappers_are_found() -> None:
    """Pins the detection: it must see the wrappers that exist, or the gate below checks nothing."""
    names = {name.rpartition("::")[2] for name in _wrappers()}
    assert {"PrivacyRoutingModel", "ManagedLLM", "KeyPoolLLM"} <= names


def test_a_chat_model_that_holds_chat_models_declares_them() -> None:
    undeclared = sorted(name for name, bases in _wrappers().items() if _MIXIN not in bases)
    assert not undeclared, f"these hold chat models but do not derive from {_MIXIN}: {undeclared}"
