"""Where the ui-design skill keeps its files, and the rule engine of its checker imported from there.

[INPUT]
- assets/prebuilt_skills/ui-design/scripts/design_rules.py: the rule engine under test
- assets/prebuilt_agents/ui_design_expert.yaml: the agent template the skill is bound to

[OUTPUT]
- SKILL_DIR, SKILL_SCRIPTS, SKILL_DOCUMENT, AGENT_TEMPLATE: the skill directory, its script directory, SKILL.md and the template
- load_design_rules: the ``design_rules`` module, imported once under a private name

[POS]
Server pytest-only helper shared by the checker tests and the live evaluation of the skill. The skill scripts run from
their own directory, so a test that needs one in process loads it by path instead of putting that directory on
``sys.path`` for the rest of the session.
"""

from __future__ import annotations

import importlib.util
import sys
from functools import lru_cache
from pathlib import Path
from types import ModuleType

_ASSETS = Path(__file__).resolve().parents[2] / "assets"
SKILL_DIR = _ASSETS / "prebuilt_skills" / "ui-design"
SKILL_SCRIPTS = SKILL_DIR / "scripts"
SKILL_DOCUMENT = SKILL_DIR / "SKILL.md"
AGENT_TEMPLATE = _ASSETS / "prebuilt_agents" / "ui_design_expert.yaml"

_MODULE_NAME = "ui_design_rules_under_test"


@lru_cache(maxsize=1)
def load_design_rules() -> ModuleType:
    spec = importlib.util.spec_from_file_location(_MODULE_NAME, SKILL_SCRIPTS / "design_rules.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {SKILL_SCRIPTS / 'design_rules.py'}")
    module = importlib.util.module_from_spec(spec)
    # A dataclass resolves its string annotations through sys.modules, so the module must be registered before it runs.
    sys.modules[_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module
