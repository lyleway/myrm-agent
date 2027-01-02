# drivers/

## Overview
The contract of every known external agent (Codex / Claude Code / Gemini / Qwen / Kimi Code / OpenCode / Pi): what it is called and which npm
package installs it, where its login lives, how it logs in and out, which transport drives it, which arguments start it,
which flags decide its permissions. Login, status, launch, install and the settings screens read one `DriverSpec`
instead of each keeping a copy of what a CLI is, so a fact changes in one place and an agent is added by one entry.
Framework-level and business-free: a host that embeds the harness gets the same contract.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Public surface of the driver registry. | ✅ |
| launch.py | Core | The command line of a known agent: `resolve_cli_args` (permission mode → flags of a CLI agent), `resolve_acp_args` (the executable that starts an ACP agent, which is its adapter's file for an agent with an adapter, and its entry args, every approval-skipping flag dropped and reported) and `resolve_app_server_args` (the subcommand of an app-server agent plus the configuration overrides it understands, everything else dropped and reported). The only place the permission facts of a contract reach a command line. | ✅ |
| host_env.py | Core | `host_owned_env(command, env)`: the variables a launch of a known agent sets last, over the environment it would otherwise start with: the contract's `host_env` plus its `inline_config`, merged into the value that variable already holds (the keys the user wrote stay, only the owned paths are set; a value that is not a JSON object is refused with `ValueError`). Applied by `toolkits/acp/runtime/_base.py::build_safe_env` after the configured environment and the account's home. | ✅ |
| registry.py | Core | The known agents: `_SPECS` holds one `DriverSpec` each, in the order agents are detected and listed, and the lookups resolve a name (`driver_for`: the executable's name, else the first agent in that order whose backend the name carries, anywhere in it or, for an agent with `match_whole_word`, as a word) or an exact executable, the agent's own or its adapter's (`command_driver`, `effective_transport`) to its contract (`all_drivers`, `known_backends`, `cli_launch_args`). The entries are checked as the module is imported (`_index`): two entries of one backend, two agents that start under one name, an agent whose starting name carries another backend's name (so that it would be found as that backend), and an adapter that runs as the name of another agent or of another adapter fail the import, not the first start. | ✅ |
| spec.py | Core | The shape of the contract. `DriverSpec` holds, per agent: what it is called (`title`, the name an agent added from it starts with, the `description` the model is given) and the `npm_package` that installs it, credential paths, the commands that log in (`login_command(remote=…)`: the flow for a browser on this machine or on another), log out and report the login (every login is the CLI's own, which the user runs in a terminal), api-key env, the transport it is driven over (`cli` with its baseline launch args, `acp` with its entry args, the one proof that it asks the host (the session mode it reports, `acp_ask_mode`, or the declaration that nothing shows it asks, `acp_no_ask_proof`), the `adapter` (`AcpAdapter`: the package, pinned release and executable of the bridge that speaks ACP in the place of an agent that does not), `bridge_state` (an adapter that keeps one session index for every account: its records name their account, and no import reads its conversations) and, when an older one cannot be spoken to, the `minimum_version` it must say in `initialize` (the adapter's, for an agent with one), whether it takes extra folders only at creation (`roots_at_create_only`), or `app_server` with the subcommand that starts its own server), the permission facts (`PermissionFlags`: the flags the host owns, taken out of a config's args with the value of the one that takes it, and for a CLI agent the args of each permission mode) and whether the agent connects to no MCP server in a folder it has not been told to trust. `match_whole_word` makes a name that merely carries the backend find the agent only when the backend stands as a word (a two-letter backend would otherwise be found inside `copilot`); it is off for every agent unless declared. Names how the CLI is relocated into a home of its own (`isolated_env`, `relocation_vars`). `host_env`, `inline_config` and `login_marker` add the host's own settings to a contract: variables set last on every launch, a JSON configuration of which the host owns some paths (`InlineConfig`), and a file of the home that a login must hold beside its credential (`login_marker`). `default_home_dir` names the home when `home_env` is unset and the home is not `home_dir` (OpenCode's XDG data directory). `executable_stem` is the key a command is found by (its file's bare lowercase name). A spec that contradicts itself cannot be built (`__post_init__`). | ✅ |

## Design notes
- **The contract names the transport**: `DriverSpec.transport` says how a known agent is driven. Claude Code is
  spawned per turn (`cli`); Gemini, Qwen, Kimi Code and OpenCode speak ACP (`acp`), Pi does through its `pi-acp` adapter (`acp`); Codex runs its own server (`app_server`). The choice belongs to the agent, not to the type a
  user stored for it, so `effective_transport` returns the contract's transport for a command that exactly is the agent
  and leaves every other command's stored choice alone (an unrecognised value included, for the layer that stored it to
  report). The exact executable name decides (`command_driver`: the basename, lower-cased, without its extension):
  a wrapper that merely carries an agent's name (`claude-code-acp`, `gemini-wrapper`) is a command of its own with no
  contract, whereas `driver_for` also accepts such a name, which suits resolving a login by a configured name. The
  executable of an adapter the contract names is the agent: it is found exactly like the agent's own. `RuntimePool.register` applies the rule, so a config stored as `cli` for `gemini` runs over ACP, and one for
  `codex` over its app server, without a migration.
- **Single owner of CLI arguments**: `resolve_cli_args` merges the baseline launch
  args with the configured args and the permission-mode mapping. The mapping is the
  sole writer of permission flags, so an explicit flag in a stored config (a permission mode or a
  `--dangerously-skip-permissions`) is stripped rather than duplicated — both the spaced
  and the `--flag=value` spellings.
  The merge works on options (a flag with the values after it), not on single
  tokens: a config restating a baseline option (`--output-format stream-json`) adds
  nothing, while the config's own repeated options all stay (`--add-dir a --add-dir b` is two
  settings; dropping the second `--add-dir` as a duplicate token would lose one of them).
  This matters because a duplicated option is resolved by the CLI's own parser invisibly, so a
  stale flag would override the mode the user selected instead of failing loudly. Stripping is scoped per backend: a
  flag name can mean something else in another CLI (gemini's `--sandbox=true` is the user's own toggle), so a shared
  strip list would silently disable what a user explicitly asked for. Unknown CLIs are
  returned untouched, since no contract exists for them and their flags may mean
  something unrelated.
- **An app-server agent is launched by its contract and given its policy per turn**: Codex's approval policy and
  sandbox are parameters of each turn, so no flag can choose them and `resolve_app_server_args` has nothing to map. It
  returns the contract's subcommand (`app-server`) followed by what the config may still carry: `-c/--config`
  overrides, `--enable`/`--disable` feature switches and `--strict-config`, with `-m/--model` and `-p/--profile` of a
  config written for `codex exec` translated to the override they stand for. Everything else (the `exec` word, the
  sandbox and approval flags) is dropped and reported for a WARNING. In `api_key` mode the server also gets
  `-c cli_auth_credentials_store="ephemeral"`: the app server reads no key from its environment, so the runtime hands
  it the login in memory and the key is never written to the agent's home. A command that is not a known app-server
  agent keeps its args as configured.
- **An ACP agent is launched by its contract**: the agent asks the host for permission and the host's policy answers
  (`AcpPermissionPolicy`), so there is no mode mapping to write. `resolve_acp_args` returns the contract's entry args
  (`--acp --approval-mode default`) followed by the configured args, minus any option the contract already states and
  minus every flag that would make the agent act without asking (`--yolo`, `-y`, `--approval-mode`, spaced and
  `--flag=value`, with their values), which `AcpLaunch.dropped` reports for a WARNING. `AcpLaunch.executable` is what is started: the command as configured, or for an agent
  with an adapter the adapter's file beside it (`pi` → `pi-acp`, the extension kept). The explicit
  `--approval-mode default` is not redundant: measured on Gemini 0.71.1 and Qwen 0.28.6, an agent started with
  `--acp` alone takes its session mode from its own settings (`autoEdit` for Gemini, `yolo` for Qwen, whose own default
  is the model-judged `auto`), so it would act without ever asking; with the flag both report `default` whatever the
  settings say, in a folder they trust or not. `plan` is never used: it would turn an agent that asks into one that
  refuses. A stored `--output-format stream-json` does not stop either agent from starting, so stored configs need no
  migration. A command that is not a known ACP agent keeps its args as configured.
- **Baseline args never carry permission flags**: `cli_launch_args` holds only the
  non-interactive output/transport arguments. Keeping permission flags out of it is
  what makes the mode mapping genuinely single-owner; otherwise a baseline flag fights
  the mapping and the last-wins parser resolves that fight invisibly.
- **One entry adds an agent, and an entry that contradicts itself cannot be built**: install, login, launch,
  permissions and the settings screens all need facts about an agent, and keeping them as fields of one record means
  a fact changes in one place. `DriverSpec.__post_init__` refuses what would otherwise fail at the first delegated
  turn: a CLI or ACP agent without permission flags, an app-server agent with them, a CLI agent that does not map
  every permission mode exactly once or whose mode starts with a flag the host does not own (a configured flag would
  repeat it), an ACP agent that gives neither the session mode in which it asks nor the declaration that nothing shows it asks, or gives both,
  an ACP agent without an adapter or an app-server agent without the launch args that start it, an adapter that is not a
  pinned release of a named package or runs as the agent's own name, an adapter or a no-proof declaration on an agent that is
  not driven over ACP, a minimum version on an agent that is not driven over ACP, an environment variable name in `host_env` or
  `inline_config` that is not one, an inline configuration that owns no path or holds a value that is not JSON, a login
  marker without credential files or with a path outside the home, a blank title, name, description or package, and a
  backend that is not the bare lowercase name of its executable. A bad entry stops the import of the
  harness, not a user's turn.
- **An agent that does not speak ACP itself is reached through an adapter, and one nothing can show to ask is refused in
  `safe`**: `DriverSpec.adapter` names the bridge package (pinned release) and the executable it installs, and a turn
  starts that executable instead of the agent's own, so the launch args of such an agent may be empty. The release is
  pinned and the floor is judged on the version the agent says in `initialize`, which is the bridge's, so an out-of-date
  bridge is named as such. An agent that has no mode in which it asks the host declares `acp_no_ask_proof` in place of
  `acp_ask_mode`: `safe` rests on the session mode the agent itself reports, so with nothing to report there is nothing to
  hold it to. `toolkits/acp/runtime/acp/ask_mode.py::ask_proof_refusal` reads that from the contract alone, so a turn and a
  preflight refuse `safe` for it before the agent is started, and only `allow_all` runs it. Pi is the one agent that is
  both: `pi-acp` 0.0.36 is pinned, 0.0.34 is the floor, and `safe` is refused with the name of `allow_all` in the message.
- **Pi's home is its agent directory**: `PI_CODING_AGENT_DIR` names the agent directory itself, so the login (`auth.json`),
  the model (`models.json`) and `settings.json` sit directly in it, with no `.pi/agent` suffix added. A launch with an
  account home points the variable there. Residual: the bridge writes its session map to `~/.pi/pi-acp/session-map.json`
  in the process HOME, which an account home does not redirect. The account-home real-binary test checks Pi's agent
  directory only, and says so in its comment, so that residual is not covered by a test.
- **The host owns some variables of a launch**: `host_env` sets fixed variables last on every launch (Kimi Code's
  `KIMI_CODE_NO_AUTO_UPDATE=1`: an agent that updates itself would run a version the contract was not checked against;
  Pi's `PI_SKIP_VERSION_CHECK=1`: pi-acp 0.0.36 would otherwise look up a newer release at each session it creates, and
  the host does not show that notice), and `inline_config` writes the host's paths into one JSON variable (OpenCode's
  `OPENCODE_CONFIG_CONTENT`, which carries the permission policy that makes each tool ask and refuses subagents and
  questions). `host_owned_env` returns both and `toolkits/acp/runtime/_base.py::build_safe_env` applies them after the
  configured environment, so a configured value cannot switch them off. An inline configuration is the one place a
  configured value is merged rather than replaced: the keys the user wrote stay. A variable that holds something other
  than a JSON object is refused, not overwritten.
- **Admission rules live in tests**: the registry cannot know which suites exercise an agent, so tests hold the rest
  of the checklist. `tests/toolkits/acp/test_login_state.py` requires the parser table of `auth/login_state.py` and
  the agents with a `login_probe` to be the same set; `tests/toolkits/acp/runtime/acp/test_real_agent_admission.py`
  requires every agent driven over ACP to have a scripted model for the real-binary suites and its `initialize`
  answer on record (`acp_contract.py`); `tests/toolkits/acp/test_contract_workflow.py` requires the contract workflow
  to install and require the binary of every agent, to run every real-binary test file there is, and to run a real turn
  of each agent through the runtime built for it (a real-binary test no job runs skips everywhere and proves nothing).
  What an agent needs of them follows from its contract: an adapter's executable and package at the pinned version, a
  floor job when it names a floor, the default mode of the real-binary suites (`allow_all` when nothing shows it asks)
  and the round trips of a host's answer only for an agent that can be shown asking; `adapter_engine.py` is the test
  contract that shows each of them red when missing.
- **The oldest version an ACP agent is spoken to is a fact of the agent; the app server's is a fact of its protocol**:
  every ACP agent is driven by the same runtime, so what a version of one is too old for belongs to that agent and is
  its `DriverSpec.minimum_version` (ACP agents only: a CLI agent has no handshake that says its version).
  `toolkits/acp/runtime/acp/startup.py::require_supported_version` judges it against the version the agent says in
  `initialize`, and the `gemini-floor` CI job reads it from the registry. Codex has a runtime of its own, so its floor
  stays with the protocol that runtime speaks (`toolkits/acp/runtime/codex/protocol.py::MINIMUM_SERVER_VERSION`, read by
  `codex-floor`).
  Either floor is the oldest version the real-binary tests run against, measured, not assumed.
