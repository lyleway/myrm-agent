"""The ui-design skill text and its rule engine name the same rules, in the same tiers and for the same tells.

[INPUT]
- assets/prebuilt_skills/ui-design/SKILL.md: the 10-Tell table, the Quality Floor checklist and the Automated Check section
- assets/prebuilt_skills/ui-design/scripts/design_rules.py: RULES, the rules the checker reports

[OUTPUT]
- Guard tests that the table row of a rule is its tell number, that the Automated Check section lists each rule under its
  tier and that the Quality Floor checklist cites each floor rule

[POS]
The agent reads the skill and runs the checker on its page; when the two disagree on a rule id or a tier, the agent is told
to fix a finding the text never explains, or to skip one that the text calls mandatory.
"""

from __future__ import annotations

import re

from tests.support.ui_design_skill_script import SKILL_DOCUMENT, load_design_rules

_ENGINE = load_design_rules()
_RULES = _ENGINE.RULES
_TIER_FLOOR = _ENGINE.TIER_FLOOR
_TIER_FINISH = _ENGINE.TIER_FINISH
_TEXT = SKILL_DOCUMENT.read_text(encoding="utf-8")
_RULE_ID = re.compile(r"`([a-z]+(?:-[a-z]+)+)`")
_TELL_ROW = re.compile(r"^\| (\d+) \|.*\| `([a-z-]+)` \|$", re.MULTILINE)


def _ids(tier: str) -> set[str]:
    return {rule.id for rule in _RULES if rule.tier == tier}


def test_the_tell_table_names_each_finish_rule_on_the_row_of_its_tell() -> None:
    in_table = {rule_id: int(number) for number, rule_id in _TELL_ROW.findall(_TEXT)}
    in_engine = {rule.id: rule.tell for rule in _RULES if rule.tier == _TIER_FINISH}
    assert in_table == in_engine, f"the 10-Tell table names {in_table} but the checker's finish rules are {in_engine}"


def test_the_automated_check_section_lists_each_rule_under_its_tier() -> None:
    for tier in (_TIER_FLOOR, _TIER_FINISH):
        listed = re.search(rf"\*\*{tier}\*\* findings \(([^)]*)\)", _TEXT)
        assert listed is not None, f"the Automated Check section no longer lists the {tier} findings"
        assert set(_RULE_ID.findall(listed.group(1))) == _ids(tier), (
            f"the {tier} findings listed in the skill differ from the checker's {sorted(_ids(tier))}"
        )


def test_the_quality_floor_checklist_cites_each_floor_rule() -> None:
    cited = set(re.findall(r"checker rule `([a-z-]+)`", _TEXT))
    floor = _ids(_TIER_FLOOR)
    assert cited == floor, f"the Quality Floor cites {sorted(cited)}; the checker's floor rules are {sorted(floor)}"
