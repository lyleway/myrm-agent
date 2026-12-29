"""Domain executable skills — browser domain-level acceleration.

[INPUT]
- (none)

[OUTPUT]
- DomainSkillStore: Read-only registry of builtin domain skill manifests.
- DomainSkillManifest: Manifest for a domain skill set.
- DomainTool: Agent-facing metadata of one builtin domain tool.
- get_global_domain_skill_store: Singleton accessor.

[POS]
Builtin domain skills for browser automation acceleration; runnable tools come from builtin.BUILTIN_DOMAIN_TOOLS.
"""

from .store import DomainSkillStore, get_global_domain_skill_store
from .types import DomainSkillManifest, DomainTool

__all__ = [
    "DomainSkillManifest",
    "DomainSkillStore",
    "DomainTool",
    "get_global_domain_skill_store",
]
