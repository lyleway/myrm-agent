# installers/

## Overview
Skill installers.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Skill installers. | — |
| base.py | Core | Provides SourceRevision (where a download came from: repository, resolved commit, requested ref, skill directory, left-out paths), InstalledSkillFiles, SkillInstaller. | ✅ |
| git_installer.py | Core | Provides GitInstaller: shallow clone of a branch or tag, or, when `ref` is a full 40-character commit SHA, a fetch of that one commit (`init` + `fetch --depth 1` + detached checkout, verified equal to the request, so a pinned install gets exactly the reviewed files; the checkout writes the work tree, so it takes the `core.security.safe_git` hardened argv and no hook or program the user's git configuration names runs during it); a URL starting with `-` is refused and the URL is separated from the options by `--`, so registry data cannot pose as a git option. Which skill of the clone a request names is decided by `_resolve_skill_dir` with the `skill_locator` primitives and never guessed: the exact path when it holds a skill, else the only skill below it when it is a plain directory, else a case-insensitive selection by path or name over every skill of the clone; a request that matches nothing, or several skills, fails instead of installing a neighbour (`safe_join_path` keeps the directory inside the clone). `exclude` leaves paths of the skill folder out (a directory takes everything below it, the skill file never) before their bytes are read, so they neither count against the size limits nor reach the security scan; the result carries a `SourceRevision` that records them. The clone is untrusted input: a symlink is followed only when its real target is inside the clone (a link leaving it is skipped with a warning; a symlinked directory is never entered by the file walk; an entry that cannot be examined, such as a link loop, is skipped on its own and never empties the install or stops the SKILL.md search), hidden and junk directories are judged by the names below the skill directory only and are never entered, paths the install step filters are skipped, and a file over the single-file limit or a skill over the total limit (`sanitizer.check_size_budget`, the decision `sanitize_skill_files` applies at install) is refused before its bytes are read. Directory scans, reads and the cleanup of the clone run in a worker thread. | ✅ |
| skill_locator.py | Core | Selection policy of the git installer, on plain directories so it is testable without git: `locate_skills` (every skill of a clone, SKILL.md in any letter case, the agent hosts' dot-directories included), `select_skill` (a path or a name in any letter case, names compared by `skill_key`; of several matches the best-ranked location wins, an ordinary path over a host directory; no match, or a tie, raises `SkillSelectionError` listing what the repository holds), `require_single_skill` (the only skill of a repository for a request that names none; no skill raises `ValueError`, several raise `SkillSelectionError`), `escapes_clone`, `find_skill_file`, `parse_skill_md_metadata`. | ✅ |
| zip_installer.py | Core | Provides ZipInstaller. | ✅ |
| batch_installer.py | Core | Provides HermesBatchParser for GUI bulk import. | ✅ |

## Key Dependencies

- `backends`
- `core.security.path` — `safe_join_path`, `is_within_boundary` (real-path containment of the clone)
- `core.security.safe_git` — `hardened_git_argv_async`, `GitHardeningError`, `HARDENED_GIT_ENV` (the hardened argv of the one command that writes the clone's work tree; the no-prompt environment of the git network commands)
- `agent.skills.market.sanitizer` — `is_blocked_file`, `check_size_budget` (the file filter and size limits of the install step)
- `agent.skills.market.skill_paths` — where skills may sit in a repository (shared with the GitHub tree scan)
- `utils.clean_yaml` — frontmatter parse of a skill file that comes from a market repository
