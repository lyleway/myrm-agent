# tests/agent/skills/

## Overview

Tests mirroring `src/myrm_agent_harness/agent/skills/` layout.

## Submodule Index

| Path | Coverage |
|------|----------|
| `market/` | Market sources (Aliyun/ModelScope) + batch installers + BaseSkillMarketService + the file-install gates that refuse a package before it is installed: names the file system cannot hold and the fixed refusal sentences (`market/test_file_install_package_names.py`), plugin documents over their decode ceiling (`market/test_file_install_document_limits.py`); the install and the preview of a package whose plugin documents are nested past the loader's limit (`market/test_market_untrusted_nesting.py`) |
| `sync/` | Manifest (`test_sync_manifest.py`), manager (`test_sync_manager.py`), quality gate, integration (`test_skill_sync.py`) |
| `evolution/` | Skill evolution pipeline components |
| `curator/` | SkillCurator lifecycle + consolidation |
| `optimization/` | Batch executor, scheduler, observability |
| `packaging/` | Skill pack/unpack/validate |
| `mcp/` | MCP proxy validation, tool name SSOT, session store + notify · `test_proxy_service.py` · `test_tool_name_utils.py` · `test_proxy_validation.py` · schema rendering: `test_schema_signature_shapes.py` (L2 signature shapes) · `test_schema_params_fields.py` (L3 nested fields and examples) · `test_tool_section_ladder.py` (the L2 budget ladder) |
| `history/` | JSONL / tracking backends |
| `runtime/` | Command path rewriting + skill script detection (`test_command_paths.py`), catalog delivery (`test_skill_catalog_delivery.py`), registry MCP lifecycle (`test_registry_mcp_lifecycle.py`), plain skill call classification (`test_skill_invocation.py`), `allowed-tools` name recognition in the trust attenuator (`test_attenuator_allowed_tools.py`) |
| Root `test_*.py` | Cross-cutting skill utilities (sanitizer, discovery service) |

## Key Dependencies

- Design reference: [SKILL_SYSTEM.md](../../../src/myrm_agent_harness/agent/skills/SKILL_SYSTEM.md)
