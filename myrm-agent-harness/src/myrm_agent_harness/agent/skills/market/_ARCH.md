# market/

## Overview
Skill market module — search, install, update, and manage skills from external sources.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Skill market module. | — |
| autoupdate.py | Core | Skill auto-update checker. | ✅ |
| file_install.py | Core | `install_skill_files`: the in-memory install pipeline under a given install root (directory-name guard → package-name guard → lifecycle-script guard → quarantine write → security score gate → version guard → transactional promote with receipts, Agent Plugin sub-skill unpack); every rejection comes back as a failed result, including a plugin document over its decode ceiling (`DOCUMENT_TOO_LARGE`; a market download reaches it only with a skill or agent header, because the 1 MiB single-file limit of `sanitize_skill_files` equals the byte ceiling of plugin.json and mcp.json) and a skill name or path component over 255 UTF-8 bytes or holding a NUL or a lone surrogate (`INVALID_PACKAGE_PATH`, refused before any directory is created; the total path length and Windows reserved names are not checked). `DOCUMENT_TOO_LARGE`, `INVALID_PACKAGE_PATH` and `INVALID_SKILL_NAME` reach the user as one fixed sentence each, the details go to the log; a refusal that names the skill shows it with each lone surrogate replaced by `U+FFFD`, so a JSON response can carry it; the temp-directory prefixes carry no package name. The `origin.json` it writes carries the download's `revision` (see `helpers.write_origin`) when the source reports one. Also `is_safe_skill_dir_name`, `resolve_install_error`. | ✅ |
| file_uninstall.py | Core | `uninstall_skill`: removes a local skill under a given install root and cascade-removes the child skills a plugin installed (by `parent_plugin` / `skill_id` origin or receipt). The install-target safety check runs before any removal, so a rejected target keeps its child skills. | ✅ |
| helpers.py | Core | Skill market helper functions (write_origin with version, parent_plugin & declared_mcp_servers provenance and, for a git install, the source revision: repository without credentials, commit SHA, requested ref, skill directory and the paths left out; ranking, dedup). | ✅ |
| preview.py | Core | `SkillPreviewResult` and its two builders: `prebuilt_preview` (a prebuilt skill is already installed, so one `SKILL.md` and no scan) and `build_preview` (security scan over every text file, the skills and MCP servers an Agent Plugin declares, and the prerequisite check against this host, fed by the manifest's `requirements` and `dependencies` sections and by `requirements.json`; a plugin document that cannot be parsed is logged and the preview lists the package itself as the one skill it installs; a prerequisite check that fails is logged and the preview carries no prerequisite report). It works on the downloaded file tree: it writes nothing to disk and reaches no network, and the prerequisite check is its only look at the host (binaries on `PATH`, importable Python packages). | ✅ |
| sanitizer.py | Core | Provides is_blocked_file, check_size_budget (the one size-limit decision: 1 MB per file, 5 MB in total; the git installer applies it before reading a file, `sanitize_skill_files` applies it at install), sanitize_skill_files. | ✅ |
| service.py | Core | Skill market service with deterministic multi-source merge, canonical archive-security mapping, dynamic source registration, Agent Plugins 1.0.0 multi-skill unpack & install MCP transparency, version downgrade guardrail validation, and managed receipt generation. `install` and `install_from_url` run `sanitize_skill_files` inside the same `except ValueError` as the download, so a refused download or a size-limit failure comes back as a failed install with its reason. `install_files` is the public in-memory install entry, a thin delegate to `file_install.install_skill_files` with the service's install root, shared by market sources, LobeHub templates, and business-layer Agent Plugin skill imports. `uninstall` is likewise a thin delegate to `file_uninstall.uninstall_skill`. A search result may pin the download (`ref`, a branch, a tag or a full commit SHA) and leave paths out of it (`exclude`); `preview` and `install` pass both to the git installer, and the install records the revision in `origin.json`. `preview` downloads and hands the files to `preview.build_preview`. `enrich_results` is the public step that adds the local install state (`installed_version`, `upgrade_available`) to results, also used for lists a source does not search for. | ✅ |
| skill_paths.py | Core | Pure path policy shared by the clone walk (`installers/skill_locator.py`) and the GitHub tree scan (`sources/github.py`), so a skill the repository browser lists is one the installer finds again: which directories may hold skills (ordinary paths first, then the agent hosts' directories such as `.claude/skills`, grouping dot-directories `.curated` and `.system`), the scan depth, and `skill_key` for comparing names. No I/O. | ✅ |
| taps.py | Core | TapSubscription, TapDirectoryScanner, and GitHubTapSource for personal/enterprise private GitHub repo catalog synchronization. | ✅ |
| transaction.py | Core | Skill installation transaction and snapshot rollback manager with immutable receipt builder. | ✅ |

| Submodule | Description |
|-----------|-------------|
| installers/ | Skill installers. |
| sources/ | Skill data sources. |

## Key Dependencies

- `backends`
- `infra.data_dir` (state root of the skill install directory and the index cache)
