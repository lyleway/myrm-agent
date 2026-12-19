"""Reader of a PTC script

[INPUT]
- toolkits.code_execution.python_program::extract_python_from_bash (POS: Reader that decides which commands the bash tool hands to Python)
- utils.python_parse::PYTHON_PARSE_ERRORS / PYTHON_LITERAL_ERRORS (POS: What the Python parser and ``ast.literal_eval`` raise for text that is not a usable program)
- vocabulary::SAFE_BUILTINS / MODULE_ATTRIBUTES / VALUE_ATTRIBUTES / MAX_TOOL_CALL_SITES (POS: What a pure PTC script may name)

[OUTPUT]
- PTCArgumentValue: Type alias for argument values read from a script.
- SkillExports: The lookup that tells which names a star import of a skill binds, as the run time module exports them.
- PtcCall: One call site of a skill function, with the arguments written as literals.
- PtcScript: Every tool a pure script can reach and its call sites.
- extract_ptc_script: Read the script a bash command carries; ``None`` unless it is pure and reaches a tool.

[POS]
Static analysis of PTC scripts for the approval stage. A script is read only when every name and attribute in it is one
the vocabulary names, so the tools the imports reach are the only things it can touch: no alias, ``getattr`` or attribute
chain leads to a function that is not named, and a star import binds only the names the script reads that its skill
exports, after the import has run (and only when the caller can say what the skill exports). A script that does anything
else returns ``None`` and takes the full approval flow, where a person reads its code.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from types import EllipsisType

from myrm_agent_harness.agent.security.ptc_script.vocabulary import (
    MAX_TOOL_CALL_SITES,
    MODULE_ATTRIBUTES,
    SAFE_BUILTINS,
    VALUE_ATTRIBUTES,
)
from myrm_agent_harness.toolkits.code_execution.python_program import extract_python_from_bash
from myrm_agent_harness.utils.python_parse import PYTHON_LITERAL_ERRORS, PYTHON_PARSE_ERRORS

# A keyword argument written as a literal: ``ast.Constant`` also holds bytes, complex numbers and ``...``.
PTCArgumentValue = str | bytes | int | float | complex | bool | EllipsisType | list[object] | dict[str, object] | None

# The names a star import of a skill binds at run time (the generated client's module ``__all__``), or ``None`` for a
# skill nothing serves.
SkillExports = Callable[[str], Collection[str] | None]

_LITERAL_NODES = (ast.Constant, ast.List, ast.Dict, ast.Tuple, ast.Set)
_SKILL_SUFFIX = "_skill"
_SKILL_ROOTS = ("skills", "tools")
_TYPE_PARAMETERS = (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple)

# Where a node starts in the source: (line, column).
_Position = tuple[int, int]


@dataclass(frozen=True, slots=True)
class PtcCall:
    """One call site of a skill function; ``arguments`` holds the keyword arguments written as literals."""

    skill_name: str
    function_name: str
    arguments: Mapping[str, PTCArgumentValue]


@dataclass(frozen=True, slots=True)
class PtcScript:
    """What a pure script can do: ``tools`` are every ``(skill, function)`` its imports reach, used or not."""

    tools: tuple[tuple[str, str], ...]
    calls: tuple[PtcCall, ...]


def extract_ptc_script(command: str, exports: SkillExports | None = None) -> PtcScript | None:
    """The script *command* carries, or ``None`` when it is not pure or reaches no skill function.

    A star import is followed only through *exports*, which the caller takes from the skills the script runs against;
    without it a script that holds one is not read, because what the import binds is not known here.
    """
    source = extract_python_from_bash(command)
    if not source:
        return None
    try:
        tree = ast.parse(source)
    except PYTHON_PARSE_ERRORS:
        return None
    return _read(tree, exports)


def _function_name(raw: str) -> str:
    """The tool name a script's identifier stands for: the client prefixes a tool with ``_`` to keep it importable."""
    return raw[1:] if raw.startswith("_") and raw != "_" else raw


class _Bindings:
    """What the script's imports and assignments give a name, flow-insensitively.

    A name with two meanings (an imported module that is also assigned) cannot be followed, so the script is not read.
    """

    def __init__(self) -> None:
        self.stdlib: dict[str, str] = {}
        self.packages: set[str] = set()
        self.skill_modules: dict[str, str] = {}
        self.skill_functions: dict[str, tuple[str, str]] = {}
        self.star_imports: dict[str, tuple[frozenset[str], _Position]] = {}
        self.values: set[str] = set()
        self._meaning: dict[str, tuple[str, str | None]] = {}
        self.consistent = True

    def _bind(self, name: str, kind: str, target: str | None) -> None:
        if self._meaning.setdefault(name, (kind, target)) != (kind, target):
            self.consistent = False

    def value(self, name: str) -> None:
        self.values.add(name)
        self._bind(name, "value", None)

    def stdlib_module(self, name: str, module: str) -> None:
        self.stdlib[name] = module
        self._bind(name, "module", module)

    def package(self, name: str) -> None:
        self.packages.add(name)
        self._bind(name, "package", None)

    def skill_module(self, name: str, skill: str) -> None:
        self.skill_modules[name] = skill
        self._bind(name, "skill", skill)

    def skill_function(self, name: str, skill: str, function: str) -> None:
        self.skill_functions[name] = (skill, function)
        self._bind(name, "function", f"{skill}.{function}")

    def star_import(self, skill: str, exported: frozenset[str], position: _Position) -> None:
        """Note that *skill*'s exports are bound from *position* on; a second import of it changes nothing earlier."""
        _, first = self.star_imports.get(skill, (exported, position))
        self.star_imports[skill] = (exported, min(first, position))

    def is_module(self, name: str) -> bool:
        return name in self.stdlib or name in self.packages or name in self.skill_modules

    def skill_of(self, node: ast.expr) -> str | None:
        """The skill a module expression stands for: an imported alias or ``skills.<skill>``."""
        if isinstance(node, ast.Name):
            return self.skill_modules.get(node.id)
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in self.packages
            and node.attr.endswith(_SKILL_SUFFIX)
        ):
            return node.attr
        return None


def _skill_module_path(module: str) -> str | None:
    """The skill a dotted module path names (``x_skill``, ``skills.x_skill``, ``tools.x_skill``); else ``None``."""
    parts = module.split(".")
    if len(parts) > 2 or (len(parts) == 2 and parts[0] not in _SKILL_ROOTS):
        return None
    return parts[-1] if parts[-1].endswith(_SKILL_SUFFIX) else None


def _bind_import(node: ast.Import, bindings: _Bindings) -> bool:
    for alias in node.names:
        name = alias.name
        if name in MODULE_ATTRIBUTES:
            bindings.stdlib_module(alias.asname or name, name)
        elif (skill := _skill_module_path(name)) is None:
            return False
        elif alias.asname is not None:
            bindings.skill_module(alias.asname, skill)
        elif "." in name:
            bindings.package(name.split(".")[0])
        else:
            bindings.skill_module(name, skill)
    return True


def _position(node: ast.expr | ast.stmt) -> _Position:
    return node.lineno, node.col_offset


def _bind_star_import(node: ast.ImportFrom, module: str, bindings: _Bindings, exports: SkillExports | None) -> bool:
    """Note a star import of a skill the caller can name the exports of.

    What it binds is settled once the whole script is known (``_bind_star_names``). A ``tools.`` module is not a skill's:
    at run time it reaches the host's own tools, whose names *exports* does not tell.
    """
    skill = _skill_module_path(module)
    if exports is None or skill is None or module.startswith("tools."):
        return False
    names = exports(skill)
    if names is None:
        return False
    bindings.star_import(skill, frozenset(names), _position(node))
    return True


def _bind_star_names(nodes: list[ast.AST], bindings: _Bindings) -> bool:
    """Bind the names the script reads that a star import supplies; the skill's other exports are never reached.

    The import gives a name its meaning from the line it is on. A name read earlier means what it meant before (a
    Python builtin, or a name the host puts in the script's namespace), so a script that reads one is not read: a
    flow-insensitive reading cannot tell a function body that runs before the import from one that runs after it.
    """
    first_read: dict[str, _Position] = {}
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            first_read[node.id] = min(_position(node), first_read.get(node.id, _position(node)))
    for skill, (exported, imported_at) in bindings.star_imports.items():
        for name in sorted(first_read.keys() & exported):
            if name.startswith("__") or first_read[name] < imported_at:
                return False
            bindings.skill_function(name, skill, _function_name(name))
    return True


def _bind_import_from(
    node: ast.ImportFrom, bindings: _Bindings, exports: SkillExports | None, module_level: bool
) -> bool:
    module = node.module
    if node.level != 0 or module is None:
        return False
    if any(alias.name == "*" for alias in node.names):
        # Inside a branch it may never run, and then the script reads after it what the import was to replace.
        return module_level and _bind_star_import(node, module, bindings, exports)
    if module in MODULE_ATTRIBUTES:
        allowed = MODULE_ATTRIBUTES[module]
        for alias in node.names:
            if alias.name not in allowed:
                return False
            bindings.value(alias.asname or alias.name)
        return True
    skill = _skill_module_path(module)
    if skill is None:
        return False
    for alias in node.names:
        if alias.name.startswith("__"):
            return False
        bindings.skill_function(alias.asname or alias.name, skill, _function_name(alias.name))
    return True


def _collect_bindings(tree: ast.Module, nodes: list[ast.AST], exports: SkillExports | None) -> _Bindings | None:
    bindings = _Bindings()
    for node in nodes:
        if isinstance(node, ast.Import):
            if not _bind_import(node, bindings):
                return None
        elif isinstance(node, ast.ImportFrom):
            if not _bind_import_from(node, bindings, exports, node in tree.body):
                return None
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            if node.id.startswith("__"):
                return None
            bindings.value(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bindings.value(node.name)
        elif isinstance(node, ast.arg):
            bindings.value(node.arg)
        elif isinstance(node, ast.ExceptHandler):
            if node.name:
                bindings.value(node.name)
        elif isinstance(node, _TYPE_PARAMETERS):
            bindings.value(node.name)
        elif isinstance(node, (ast.Match, ast.TypeAlias)):
            return None
    if bindings.star_imports and not _bind_star_names(nodes, bindings):
        return None
    return bindings if bindings.consistent else None


def _name_allowed(node: ast.Name, bindings: _Bindings, parents: dict[ast.AST, ast.AST]) -> bool:
    name = node.id
    if bindings.is_module(name):
        # A module is only ever dotted into: a bare use would pass it on to code that is not read.
        parent = parents.get(node)
        return isinstance(parent, ast.Attribute) and parent.value is node
    return name in bindings.skill_functions or name in bindings.values or name in SAFE_BUILTINS


def _attribute_allowed(node: ast.Attribute, bindings: _Bindings, parents: dict[ast.AST, ast.AST]) -> bool:
    if node.attr.startswith("__"):
        return False
    base = node.value
    if isinstance(base, ast.Name):
        if base.id in bindings.stdlib:
            return node.attr in MODULE_ATTRIBUTES[bindings.stdlib[base.id]]
        if base.id in bindings.packages:
            parent = parents.get(node)
            return node.attr.endswith(_SKILL_SUFFIX) and isinstance(parent, ast.Attribute) and parent.value is node
    return bindings.skill_of(base) is not None or node.attr in VALUE_ATTRIBUTES


def _literal_arguments(call: ast.Call) -> dict[str, PTCArgumentValue]:
    arguments: dict[str, PTCArgumentValue] = {}
    for keyword in call.keywords:
        if keyword.arg is None or not isinstance(keyword.value, _LITERAL_NODES):
            continue
        try:
            arguments[keyword.arg] = ast.literal_eval(keyword.value)
        except PYTHON_LITERAL_ERRORS:
            continue
    return arguments


def _call_site(node: ast.Call, bindings: _Bindings) -> PtcCall | None:
    func = node.func
    if isinstance(func, ast.Name) and func.id in bindings.skill_functions:
        skill, function = bindings.skill_functions[func.id]
        return PtcCall(skill, function, _literal_arguments(node))
    if isinstance(func, ast.Attribute) and (receiver := bindings.skill_of(func.value)) is not None:
        return PtcCall(receiver, _function_name(func.attr), _literal_arguments(node))
    return None


def _read(tree: ast.Module, exports: SkillExports | None) -> PtcScript | None:
    nodes = list(ast.walk(tree))
    bindings = _collect_bindings(tree, nodes, exports)
    if bindings is None:
        return None
    parents = {child: node for node in nodes for child in ast.iter_child_nodes(node)}
    tools = set(bindings.skill_functions.values())
    sites: list[tuple[int, int, PtcCall]] = []
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if not _name_allowed(node, bindings, parents):
                return None
        elif isinstance(node, ast.Attribute):
            if not _attribute_allowed(node, bindings, parents):
                return None
            if (skill := bindings.skill_of(node.value)) is not None:
                tools.add((skill, _function_name(node.attr)))
        elif isinstance(node, ast.Call) and len(sites) < MAX_TOOL_CALL_SITES and (call := _call_site(node, bindings)):
            sites.append((node.lineno, node.col_offset, call))
    if not tools:
        return None
    return PtcScript(tuple(sorted(tools)), tuple(call for _, _, call in sorted(sites, key=lambda site: site[:2])))
