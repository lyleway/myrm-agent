# browser_domain_skills/

## Overview

Read-only REST API for the builtin browser domain skills. The skills are defined in code, so the API lists and
details them and offers no write route.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Re-exports router | ✅ |
| router.py | Core | List endpoint over the builtin `DomainSkillStore` | ✅ |

## Key Dependencies

- `myrm_agent_harness.toolkits.browser.domain_skills` — `get_global_domain_skill_store` singleton
