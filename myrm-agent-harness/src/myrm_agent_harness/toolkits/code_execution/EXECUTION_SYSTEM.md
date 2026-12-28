# Execution System 系统设计

## 设计目标

为 AI Agent 提供安全、高性能的代码执行环境。采用 **Agent-in-Sandbox** 架构：Agent 与代码在同一容器内执行，消除远程执行的延迟和复杂性。

---

## PTC 家族（Programmatic Tool Calling）

**PTC** = 用 Python 脚本在沙箱里程序化调用工具/能力，**中间结果不灌回 LLM context**。

Myrm 有两个 PTC 分支（同族、不同实现路径）：

```
PTC（程序化工具调用）
├── MCP PTC — MCP schema 超出 Turn1 预算时，脚本批量调 MCP
│     路径：skill_select → file_read(/mcp/...) → bash_code_execute → skills.*/tools.* IPC
│     触发：普通聊天（用户无感）
│
└── DW PTC — 单会话大任务，脚本并行 spawn 子 agent
      路径：Dynamic Workflow → inject_ptc → ptc/ Workflow RPC（spawn_subagent + notify + llm_query）
      触发：用户开「工作流」模式
```

| 分支 | 脚本调什么 | 实现 | 代码锚点 |
|------|-----------|------|----------|
| **MCP PTC** | MCP 工具与 OpenAPI 服务的端点（经 Skill 文档；OpenAPI 端点同样命名为 `mcp__{service}__{operation}`） | bash 沙箱 + `skills.*/tools.*` IPC | `agent/_factory/external_tools.py`, `bash_code_execute` |
| **DW PTC** | 子 agent 编排 + 进度 | `ptc/` Workflow RPC 桥 | `dynamic_workflow/`, `inject_ptc_for_python_execution` |

**实现边界**：

- `bash_code_execute` Turn1 **不** inject `myrm_tools` stub（CI：`test_bash_native_ptc_removed.py`）。
- `ptc/` RpcServer **仅**服务 DW PTC（`inject_ptc_for_python_execution`）。
- MCP PTC 与 DW PTC 同族，实现路径分离。
- MCP PTC 的 `skills.*` 命名空间只在宿主自己读到代码的执行里存在：内联 Python，以及裸 `[cd <工作区根> &&] python[3] <file>.py` 形态、且导入宿主能服务的 MCP 技能的保存脚本（`saved_script.py`；脚本以 `__main__` 在同一进程内执行，服务端范围 `script_file` 拒绝一切 MCP 工具，须在内联 Python 里调用以走命令级审批）。带参数、管道、环境变量前缀等其他启动形态交给 shell，没有该命名空间。

**产品对外**：仅暴露 **动态工作流（DW PTC）**；MCP PTC 为引擎内部能力。

详细 RPC 设计见 [ptc/_ARCH.md](ptc/_ARCH.md)。

---

## 系统架构

```
┌─────────────────────────────────────────────────────────────┐
│                    myrm-control-plane                       │
│            容器生命周期管理（创建/休眠/唤醒/销毁）              │
└──────────────────────────┬──────────────────────────────────┘
                           │ 容器边界
┌──────────────────────────▼──────────────────────────────────┐
│                  myrm-agent-harness (容器内)                │
│                                                              │
│  ┌──────────────────────────────────────────────────────┐   │
│  │                   Agent 层                            │   │
│  │  BaseAgent / SkillAgent → tools (bash/file_ops/...)   │   │
│  └──────────────────────┬───────────────────────────────┘   │
│                         │ ContextVar (get_executor)          │
│  ┌──────────────────────▼───────────────────────────────┐   │
│  │              toolkits/code_execution                        │   │
│  │                                                        │   │
│  │  ┌─────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────┐ │   │
│  │  │ config  │  │ factory  │  │ platform │  │code_detector │ │   │
│  │  └────┬────┘  └────┬─────┘  └──────────┘  └──────┬───────┘ │   │
│  │       │            │                                   │   │
│  │  ┌────▼────────────▼─────────────────────────────┐    │   │
│  │  │              executors/                         │    │   │
│  │  │  CodeExecutor (ABC)                            │    │   │
│  │  │    └─ LocalExecutor                            │    │   │
│  │  │         ├─ execute() — Python 子进程           │    │   │
│  │  │         ├─ execute_bash() — 持久化 Bash 会话   │    │   │
│  │  │         └─ read_file/write_file/list_files     │    │   │
│  │  └────────────────────────────────────────────────┘    │   │
│  │       │                                                │   │
│  │  ┌────▼────────────────┐  ┌───────────────────────┐   │   │
│  │  │    security/         │  │    workspace/          │   │   │
│  │  │  ┌─ analyzer        │  │  Workspace + Service   │   │   │
│  │  │  ├─ blacklist       │  │  (会话文件空间管理)     │   │   │
│  │  │  ├─ validator       │  └───────────────────────┘   │   │
│  │  │  ├─ ast_parser      │                               │   │
│  │  │  └─ sanitizer       │                               │   │
│  │  └─────────────────────┘                               │   │
│  │       │                                                │   │
│  │  ┌────▼────────────────┐                               │   │
│  │  │    session/          │                               │   │
│  │  │  PersistentSession  │                               │   │
│  │  │  (长驻 Bash 进程)   │                               │   │
│  │  └─────────────────────┘                               │   │
│  └────────────────────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────┘
```

---

## 核心组件

### 1. CodeExecutor（执行器协议）

统一的代码执行抽象接口，定义了 Agent 执行代码所需的全部操作：

| 方法 | 类型 | 说明 |
|------|------|------|
| `execute(context)` | 抽象 | Python 代码执行 |
| `execute_bash(context)` | 抽象 | Bash 命令执行 |
| `read_file(path)` | 默认实现 | 读取文件内容（经 shell 分片读取十六进制，字节无损，不受输出脱敏与截断影响） |
| `write_file(path, content)` | 默认实现 | 写入文件（32 KiB 分片 base64，大文件不触及单参数上限，失败抛 `OSError`） |
| `list_files(path)` | 默认实现 | 列出目录文件 |
| `bind_workspace(path)` | 具体 | 绑定工作目录 |
| `close()` | 虚拟 | 异步资源清理（级联释放 Bash 会话与沙箱句柄，支持 `async with`） |

**生命周期**：`bind_workspace(path)` → 执行操作 → `close()`

**ContextVar 管理**：所有工具通过 `get_executor()` / `set_executor()` / `require_executor()` 共享 executor 实例，避免 LangGraph checkpoint 序列化问题。

### 2. LocalExecutor（本地执行器）

`CodeExecutor` 的本地实现，直接在当前进程环境中执行代码：

- **Python 执行**：每次调用创建独立子进程，通过 wrapper script 注入模块黑名单。内置 **Actionable Diagnostic Hints** 机制，拦截 `ModuleNotFoundError` 并追加 `python -m pip install` 修复建议，引导大模型自主纠错（`skills` 是虚拟命名空间而不是可安装的包，其错误改给出调用技能的正确写法）。
- **Bash 执行**：通过 `PersistentSession` 维护长驻 Bash 进程。POSIX 上每条命令（bash 工具的前台命令连同前置的注入头 `scripts/resilience_init.sh`）都由 `security/script_armor.py` 落盘成脚本（工作区 `.myrm/exec/` 下的 0700 文件，命令结束即删；会话启动时清扫被杀死的进程遗留的旧脚本）、交给长驻 Shell 的子 bash 执行：命令里的 `cd`、`export`、函数定义、`trap`、`exit`、`exec` 只作用于这个子进程，带不到下一次调用，也改不了、杀不了长驻 Shell，工具描述据此对模型说「不保证跨调用保留」。脚本写不出来（磁盘满、目录不可写）时命令不运行，返回说明原因的失败结果，绝不未经装甲直接送进长驻 Shell。跨命令保持的只有会话配置的环境变量（`SessionConfig.env`）与按命令注入的 `CommandEnv.sticky`（凭证 `scoped` 按命令注入并在命令后清除）。Windows 的命令直接进入长驻 Shell 执行
- **文件操作**：直接使用 `pathlib` 本地 IO，零网络开销
- **授权目录与 shell**：bash 与后台进程仅在 OS 沙箱生效时（Seatbelt / bwrap / AppContainer；容器内 AUTO 模式不启用沙箱）可以使用授权目录：可读写目录并入沙箱可写路径，只读目录只加入可读路径，授权目录里的 `.git/config` 与 `.git/hooks` 仍只读；命令校验器只在沙箱生效时对这些目录放行路径检查，没有沙箱时仍拒绝点名授权目录的命令。常驻 shell 的沙箱在启动时固定，授权集合变化会换用新的 shell（会话键带授权签名），旧 shell 的工作目录与环境变量不保留。旧 shell 里有命令在跑或排队、且新授权保留了旧授权的每个目录（只增加目录，或把只读改为可写）时，旧 shell 退役：在跑的命令跑完，排在它后面的命令轮到时被拒绝并改在新 shell 里执行，旧 shell 在那之后关闭；收回目录或把可写降为只读时旧 shell 立即关闭，在跑的命令一并终止，因为它仍持有旧权限；关闭执行器时，退役中的 shell 连同其命令一并终止。只认 `declared` 与 `session` 根。Python 脚本走自己的审计钩子，写入只限工作区与临时目录，因此无法写入授权目录。钩子判断「在工作区或临时目录里」按完整的路径段比较：与工作区同名前缀的同级目录（`/work` 与 `/work-evil`）在外面。
- **文件操作边界**：原生文件操作的边界是工作区加上用户在本会话批准的目录（`executors/granted_roots.py` 读取与权限引擎同一份 `AccessGrants`：声明根、本会话记住的目录与批准当次调用打开的目录）；边界之外的路径一律拒绝，只读授权的目录拒绝写和删。容器内的 `/workspace/...` 路径别名统一由 `core/security/path/typed_path.py` 的 `container_relative` 解析成工作区相对路径，执行器的 `resolve_path` 与权限引擎的 `opened_path` 读同一份别名，引擎判定的就是执行器打开的那个文件；读取 `.gz` 文件时解压结果上限为 `MAX_GUNZIP_BYTES`（64 MiB），超出即拒绝，避免几 KB 的压缩包展开成数 GB。
- **只读工作区**：当前运行绑定的 OCap 句柄不含 WRITE（如 Verifier 的 READ+EXECUTE 句柄）时，`LocalExecutor` 把该次执行视为 `readonly_workspace`：原生写/删被拒绝，Python 子进程的写入守卫与 Bash 会话的 OS 沙箱（`SandboxPolicy.writable_paths` 为空，`/tmp` 草稿目录仍可写）同时生效。只读运行使用独立的 Bash 会话（会话键带 `_readonly` 标记），不复用也不污染可写会话。Bash 工具的后台作业（`run_in_background`）同样如此：`_background_spawn.py` 默认按句柄收窄为只读并以空 `writable_paths` 生成沙箱策略。MCP 服务器等 harness 自有进程显式声明 `ExecutionContext.harness_owned=True`，不继承任何 agent 的句柄。容器内部署没有嵌套 OS 沙箱，Shell 写入不被 OS 阻止。
- **可写根与受保护元数据**：OS 沙箱把整棵工作区目录树授予写权限，工作区根的策略由 `sandbox/policy_bridge.py::build_workspace_sandbox_policy` 统一生成（持久 Bash 会话、Python 子进程、后台作业、测试执行器都经过它）。可写根不得包含受保护根：等于或包含 `DANGEROUS_PATHS` 任一项（用户主目录、盘符根、`/`）的目录抛出 `UnsafeWorkspaceError`，不会被静默丢弃；位于受保护根之内的子目录仍可授予，授权只覆盖它自己的子树。只读运行不授予任何写权限，不受此限。工作区内每个已存在仓库（工作区根及其直接子目录，含 `.git` 指针文件/软链指向工作区内的 git 目录，如 worktree）的 `.git/config` 与 `.git/hooks`（`core/security/path/rules.py::EXECUTABLE_GIT_METADATA`）在 `SandboxPolicy.read_only_subpaths` 中保持只读；这些仓库的 submodule 不论嵌套多深（`.git/modules/**` 下的 git 目录，以及 `core.worktree` 指向的工作树里的 `.git` 指针文件）一并受保护。可写根以下、位于受保护路径之上的每一级目录（含 `.git` 与仓库目录本身）也被钉住（`sandbox_types.py::movable_ancestors`；seatbelt 用 `literal` 拒绝，bwrap 先把它们绑到自身成为挂载点），不能改名后改内容再改回，也不能替换成指针文件：宿主随后在该仓库执行的 git 调用（`core.fsmonitor`、`core.hooksPath`、hook 脚本）因此不会运行沙箱写入的内容。seatbelt（`deny file-write*` 在可写允许之后）与 bwrap（可写绑定之后的 `--ro-bind` 覆盖）强制执行，AppContainer 不强制。边界：保护只覆盖策略生成时已存在的仓库与路径，沙箱内新建的仓库（`git init`、`git clone`）自带可写配置，没有 `.git/hooks` 目录的仓库（`init.templateDir` 置空创建）该目录无从保护，嵌套超过一层的非 submodule 仓库不在发现范围内；受保护仓库内写配置的 git 命令（`git config`、`git remote add`、`git push -u`）会失败。seatbelt 配置串里的路径经转义（`\\` 与 `\"`），工作区路径不能闭合字符串字面量去追加规则。容器内部署没有嵌套 OS 沙箱，这一层不适用，也不会因此拒绝工作区。
- **各平台验证状态（2026-10-28）**：上一条的保护在不同平台上核实的程度不同，不要把没跑过的平台当作已验证。macOS（seatbelt）：`tests/toolkits/code_execution/sandbox/test_seatbelt_read_only_subpaths.py` 用真实 `sandbox-exec` 起命令，验证改名换走、子模块配置与指针改写被拒（Darwin 25.5.0、git 2.38.1 上通过）。Linux（bwrap）：`test_bwrap_read_only_subpaths.py` 只检查生成的参数顺序，没有在 Linux 上真实运行过 `bwrap`，这一侧的效果是由参数推断的、不是实测。Windows（AppContainer）：不强制只读子路径，也没有 Windows 实机验证。宿主自己发起的只读 git 调用经 `core/security/safe_git/` 加固（对象是工作区里的仓库自带配置，与上面的沙箱互补：沙箱管命令写什么，加固管宿主读仓库时会不会跑出仓库指定的程序），其测试在 `tests/core/security/safe_git/`，macOS 上用真实 git 通过（含真实 git-lfs 3.7.0 的用例，未装 git-lfs 时跳过），Windows 上被跳过（用到 POSIX 脚本）；列出仓库配置来源要用 `git config --show-scope`（git ≥ 2.26），更旧的 git 会使加固抛出 `GitHardeningError`、该次 git 调用被拒绝，而不是放行。提交、合并、`worktree add`、检出、变基、`read-tree -u` 等会修改仓库的流程同样经它，且不运行仓库钩子（含更新引用时的 `reference-transaction`）、不签名；已知未覆盖：git-lfs 在对象缺失时仍会向仓库指定的主机发 1 次未认证请求（不运行程序、不发凭据），其读取仓库设置的键靠逐键真实用例防回归、不声称穷尽；仓库本地含 `includeIf` 的仓库会被拒绝；文件夹的 `.git` 必须指向它自己的仓库：写树命令（对象只读的子命令除外）之前，`core/security/safe_git/layout.py` 先证明这一点，否则抛 `GitHardeningError`。放行：库内的 `.git` 目录、linked worktree（`.git` 文件指向 `<公共目录>/worktrees/<名>`，且该目录里的 `gitdir` 回指这个 `.git` 文件）、子模块检出（`core.worktree` 所指目录里的 `.git` 回指本仓库的 git 目录）、目录位于其中的裸库；拒绝：独立 git 目录（`git init --separate-git-dir`：git 不记录谁拥有某个 git 目录，它与被塞进来的指针无法区分，所以这类工作区里应用自己的 git 功能不可用；沙箱环境快照 `sandbox_snapshot.py` 的 `Git:` 行在 `status` 没有结果时（该布局被拒、超过 1 秒的限时、git 缺失）写 `unknown`，不写成 `clean`，用例见 `tests/toolkits/code_execution/test_sandbox_snapshot_git_state.py`；这一行的分支名仍由不经加固的 `git rev-parse --abbrev-ref HEAD` 读取（真实 git 2.38.1 上该命令不触发仓库配置里的 `core.fsmonitor`），`.git` 指向别的仓库的工作区会显示那个仓库的分支）、`.git` 软链或 junction、普通 `.git` 里的 `commondir`、复制出来的 linked worktree 目录、指向另一个仓库的指针、`core.worktree` 指向空目录、另一个仓库、上级目录、仓库外的相对路径或不存在的路径、配置了工作树的裸库（git 2.38.1 实测：裸命令 `commit` 会移动另一个仓库的 `main`，`tests/core/security/safe_git/test_repository_layout.py` 与 `test_redirected_repos.py` 都先用裸命令对照）；普通仓库与 linked worktree 靠读文件证明、不多起 git 进程，子模块检出、设置了 `core.worktree` 的仓库、裸库和环境里带 `GIT_DIR` 等变量的调用多一次 `git rev-parse`（用统计进程数的用例断言）；`init` 只在目录里已有 `.git` 时才判断布局；Windows 上 junction 与盘符路径的判断没有实机验证；快照仓库跑在应用自己的裸库上、不读工作区配置；知识库仓库（`toolkits/wiki/portability/vault_git.py`）的自动提交同样经它：知识库根上的 `.git` 与根之下嵌套的仓库都可能以文件形式（压缩包、同步盘、备份还原）到达，所以它们配置里指定的程序（`fsmonitor`、钩子、过滤器）在快照时不运行（git 2.38.1 实测：同一批仓库用裸 `git` 命令提交时，根上的 `.git` 触发 `fsmonitor`、`post-commit`、`reference-transaction` 与 `.gitattributes` 指定的 clean 过滤器，嵌套仓库和以文件形式指向别处的 `.git` 触发 `fsmonitor`；经加固入口提交都不触发，用例见 `tests/toolkits/wiki/test_vault_git_hostile_repo.py`）；含 `includeIf` 的知识库不提交，返回 `skipped_reason="unsafe_repository"` 并记 WARNING；知识库的仓库还必须是它自己的：`vault_git.py` 在 `add -A` 之前调用 `require_own_repository`，由框架的布局证明拒绝 `.git` 软链或指向另一个仓库的 `.git` 文件、`commondir` 文件、指向库外的 `core.worktree` 与独立 git 目录，这些都不提交（裸命令的快照会把提交写到另一个仓库的当前分支上或读取另一个目录，git 2.38.1 实测，用例同上）；知识库本身是另一个仓库的 linked worktree 时，快照落在它自己的分支上；该层额外多一条 git 进程（一次配置列表，与每条写树命令前的那条相同；按进程数计，没有单独测时间，下面的 +122 ms 不含这一层）；用户自己放在知识库 `.git/hooks` 里的钩子在 Myrm 触发的快照中不运行，用户自己用 git 或 Obsidian Git 的操作不受影响；一次快照（4 条 git 命令）多约 122 ms（macOS、git 2.38.1，7 次取中位数，200 与 2000 个文件几乎相同），在工作线程里执行；本地模式下由 `app/services/wiki/memory_to_wiki.py:93-94` 强制开启版本控制；`status` 与 `diff` 不进入 submodule 工作树（`--ignore-submodules=dirty`），所以应用内的状态与差异对 submodule 内部的未提交改动不可见；10 万文件以上的仓库加固开销没有实测。
- **沙箱环境快照的生成与注入**（`sandbox_snapshot.py`，由 `agent/workspace_rules/middleware.py` 注入）：快照在每个对话线程里只生成一次（线程的工作区变了再生成一次）：第一次发现线程里没有快照的模型调用在工作线程里生成它（探测进程不占住事件循环），并随这次调用的响应（`ExtendedModelResponse`）写入检查点状态的私有键 `workspace_snapshot` / `workspace_snapshot_root`，之后每次模型调用读回同一份文本，所以位置 [2] 的字节不会随 agent 改文件而变；这次调用的模型请求失败则什么都不写，重试时再生成一次；探测限时 3 秒（`_SNAPSHOT_DEADLINE_MS`，经 `run_bounded` 跑在守护线程里）：没在限时内答复的探测被抛弃，线程的快照存为空串并就此冻结（之后既不再探测，也不注入快照块，规则文件照常注入），所以挂住的 git 或二进制最多拖慢一次第一次调用，不会拖住每次调用或进程退出；探测抛异常则仍什么都不存，下一次调用重试；不设钩子节点，所以不会给每次模型调用多加一个图步骤和一条检查点；规则文件仍每次实时读取；信任门拦截的工作区不探测、不注入。实测（macOS、git 2.38.1，git 仓库，新线程第一次模型调用，5 次）：事件循环最长停顿 8–13 ms；5 轮、每轮 10 次模型调用、8000 字符工具结果、产品的 SQLite 检查点：115 条（与不装这个中间件相同）；探测挂住 8 秒时新线程的第一次模型调用 3.28 s 返回、进程 3.57 s 退出，存下空串，没有限时时是 8.43 s 与 8.89 s（各 1 次，探测由测试替身挂住）。一次快照最多起十个进程：三条 git 命令（状态命令前的 `git config` 列表限时 5 秒，其余 1 秒）加每个找到的运行时二进制一条版本命令（最多七条，各 1 秒），常规仓库布局下限时之和 14 秒，少数布局再多一条 5 秒的 `git rev-parse`，其中 7 条版本命令挂住是用 7 个真实的桩可执行文件（`exec sleep 5`）量过的：整次快照 7.10 s、起 10 个进程（3 条 git、7 条版本命令），经限时 3.00 s 返回空串（各 1 次）；git 命令挂住没有构造，14 秒是按代码相加的上界；git 仓库里实测 0.3–0.7 s，最多 1.5 s（4 批，macOS，机器负载 11–26）。`Available Runtimes` 一行只列二进制真正运行并报出版本的运行时：rustup 代理没装工具链、启动器桩都不列，`python3` 不能运行时试 `python`，Java 的版本在 stderr、由 `java -version` 读出；包管理器与 CLI 工具两行仍只按 PATH 里有无判断，没有逐个运行。快照里的 `Git:` 与文件列表是对话开始时的状态，`Guidance` 行向模型说明了这一点。顶层条目名来自第三方文件名，渲染前把换行、控制符与双向控制符换成空格，经 `core/security/detection/content_boundary` 的 `sanitize` 中和框架标记，命中注入措辞的名字写成 `[name withheld]`，单个名字最长 80 个字符，普通名字原样输出；分支名与工作目录不在这次清洗范围内。用例：`tests/agent/workspace_rules/test_middleware_run_scope.py`（真实 `create_agent` 与产品的 SQLite 检查点，含事件循环停顿、检查点条数、中断后恢复、首次调用失败、探测挂住、探测期间中止运行、流式运行）、`tests/agent/workspace_rules/test_middleware.py`（`TestAProbeThatOutrunsTheDeadline`：限时、空串冻结、规则照常注入）、`tests/agent/workspace_rules/test_snapshot_hanging_binaries.py`（PATH 上只有真实挂起的运行时桩可执行文件）、`tests/toolkits/code_execution/test_sandbox_snapshot_entry_names.py`（真实文件名）、`tests/toolkits/code_execution/test_sandbox_snapshot_runtimes.py`（PATH 上只有桩可执行文件的真实子进程）。
- **执行证据**：每次真正启动进程前（Python、Bash，以及非 harness 自有的后台作业），执行器向当前 `track_execution()` 作用域写入证据（`execution_evidence.py`，ContextVar）；Verifier 的 PASS 闸门读取该证据（无证据的 PASS 不构成结论），被命令校验器拒绝的命令不计入，MCP 服务器启动不计入。证据只证明“启动过进程”，不证明验证充分：Verifier 跑一条无关命令即可满足闸门，验证质量仍取决于 Verifier 的提示词与模型。

#### Language routing (`code_detector` + `python_program` + `python_evidence`)

`toolkits/code_execution/code_detector.py` classifies incoming shell input as Python or Bash before execution. It composes two readers: `python_program.py` (SSOT) says which Python program the command consists of, `python_evidence.py` says whether the text is itself Python source. `agent/meta_tools/bash/BashExecutor` consumes the detector and routes to `CodeExecutor.execute()` or `execute_bash()`; syntax pre-check uses the same `python_extractor.validate_python_syntax` and checks the model's own program: for skill code that is `SkillExecutionContext.user_code`, the text after the IPC client, which the wrapper compiles as a program of its own (so a leading `from __future__` import is valid, as it is at run time). It compiles exactly as the wrapper does, with top-level `await`, `async for`, `async with` and async comprehensions allowed (`ast.PyCF_ALLOW_TOP_LEVEL_AWAIT`; the script keeps module scope, so line numbers, string literals and `global` behave as in plain execution), so it passes every script the wrapper can run and refuses a top-level `return` wherever it appears. An error reads ``SyntaxError: <message>, line N, column M: `<that line>` ``: the line counts from the first line of the model's program and the text is quoted (cut to 160 characters around the column), so the model can fix it without re-reading the whole script. Text the parser cannot take at all (nested or chained too deeply, a lone surrogate) is refused with ``Python code cannot be parsed (<ExceptionClass>): ...`` instead of an uncaught exception.

A command is handed to the Python wrapper as a wrapped program only when it is one Python program and nothing else: the wrapper runs that program alone and drops every other word of the command, and Python must receive the text a shell would have passed on. `read_python_program` reads three shapes, alone or after `cd` statements (joined by `&&`, `;` or a line break): `python3 -c "..."` (the one word after `-c` as the shell lexer resolves its quotes, free of `$` and backtick expansion; a closing `;` or `2>&1` is tolerated, and an unquoted payload is kept as written so the parser reports what is wrong with it), a `python3 [-] <<EOF` heredoc whose body the shell passes on unchanged (a quoted marker, or a body without `$`, a backtick or a backslash escape; `<<-` with tab-indented lines is not unchanged), and a `cat > file.py <<EOF` / `cat <<EOF > file.py` heredoc whose body is valid Python, alone or followed by `python3` on that same file (a heredoc that writes any other file, such as JSON, ini or `.env`, goes to the shell as written); a command with more than 32 `<<` is read as no heredoc program, because each opener without a closing marker costs a scan of the rest of the command and real programs carry a few. A command that holds a Python program in any other shape is a shell command and a shell runs it as written: a compound or piped command (`a && python3 -c ...`, `python3 -c ... | tr`), a redirect, an environment prefix, a path-spelled or wrapped interpreter (`/usr/bin/python3`, `uv run python`, `time python3`), other flags or arguments, a payload the shell would expand, a program behind `||` (it runs only when the `cd` before it failed), a `cd` target the shell would expand (`~`, a glob or brace pattern, `$`). The wrapper also starts in the workspace root and runs no `cd`, so a program behind `cd` is the same program only where every `cd` target ends in the root (`.`, `/workspace`, the root's own path, symlinks resolved: `saved_script.names_workspace_root`, the one judgement the saved-script shape shares), and `PythonProgram.cd_targets_outside_root(workspace_root)` names the targets that leave it. `BashExecutor._prepare_execution` refuses such a command before anything runs (`BashExecutionError`, category `PYTHON_DIRECTORY_UNSUPPORTED`) and its message itself names the ways out, because the default chain shows the model the message and not the hint: name the directory in the program (`os.chdir(...)`, paths below the root) or save the program to a file and run `cd <dir> && python3 <file>.py`, a shell command that enters the directory. It is refused and not handed to a shell because the guards read the command as Python and stand down for it on the strength of the wrapper's audit hook (below), so a shell must never run a text they read as Python. A foreground shell command in which a command runs `python -c` is refused by the command validator with the ways to run it (send it alone as the whole command, a `python3 - <<'PY'` heredoc, or a script file; the refusal text is `shell_command_rules.PYTHON_INLINE_EXECUTION`): `security/inline_python.py` reads the words of each command line, so an interpreter spelled with a path, a version or options (`python3 -u -c`, `python3.12 -c`) or behind `sudo` or `uv run` is refused, and a sentence that only names `python -c` (`git commit -m "...python3 -c..."`, a comment, a `cat > note.md` heredoc) is not; a background job, and a build or test command that auto-yields into one (both start through `spawn_background`), is read by a real shell after that gate: its text verdict refuses a `python -c` in it even alone, since no wrapper runs it there (the refusal is `shell_command_rules.PYTHON_INLINE_IN_BACKGROUND`, which names a script file), then its path and host verdicts; otherwise it runs as written. Raw Python source that imports a skill or a built-in tool is not a wrapper: the router recognises it by its syntax tree, and `extract_python_from_bash` carries it for PTC detection only when `python_evidence` agrees, so shell text that merely mentions a skill import (`grep "from skills.x_skill import" .`, `printf '...' | python3 -`, a `cat > notes.txt` heredoc) is never run as Python. The wrapper that was read (`CodeDetectionResult.wrapper`) picks the rewrite hint the model gets, not the words of the command.

Input that is not such a program is routed by its syntax tree. It is Python when it parses and holds a construct a shell line cannot be (an import, `def`, `class`, a loop, `with`, `try`, `if`, an augmented or annotated assignment, `del`, `raise`, `assert`, `await`, `match`), a call statement such as `print(1)`, or an assignment from a call (`resp = requests.post(url)`). Bare words, arithmetic-looking lines and plain assignments (`ls`, `ls -la`, `FOO=bar`, `OUT=result.txt`) parse too but hold none of these, so they stay shell: a shell word cannot hold a call. Text that does not parse is Python only when its first code line opens with `import X`, `from X import`, `def`, `async def` or `class`, so the model gets the interpreter's `SyntaxError` instead of a shell's "command not found"; text over 32,768 characters is judged by that opening line alone. Words inside strings (`grep "await" src/`) route nothing. The router is a pure function of the text and parses under `COMMAND_TEXT_FILENAME` (`utils/python_parse.py`, shared with the `myrm_tools` guard), so the compiler's `SyntaxWarning` for a shell regex such as `"\d+"` is silenced for that file name only. Three kinds of command route wrongly by construction and are pinned in `tests/toolkits/code_execution/test_command_routing_cases.py`: Python that does not parse and does not open like Python, a PowerShell call such as `echo("hi")`, and an ImageMagick `import file`.

`detect_for_execution(command)` is the executor's routing as one call: it strips the command, unwraps one Markdown fence and asks the detector, so a check that depends on a command's language judges it in the language it runs in (Python wrapped in a fence is still Python). The reserved-import guard (`tool_guard`) asks it for that reason: its syntax-tree scan reads imports that its line scan cannot (`import os, myrm_tools`, `if x: import myrm_tools`). `runs_as_python(command, run_in_background=…)` is the single predicate for "no shell reads this text": the route is Python, and a background spawn is always read by a shell. For every command this predicate accepts the executor takes the wrapper or refuses the command (a `cd` that leaves the workspace root), so a text a guard read as Python is never run by a shell. Guards written for shell syntax use it to stand down for Python source: the permission engine's ANSI-C / locale quoting layer (`$'`, `$"` are regex end anchors in Python) and the bash tool's detached-`&` guard (`a & b` is a bitwise operator). Python source runs inside the wrapper, whose PEP 578 audit hook refuses `subprocess` and `os.system`, so the text cannot reach a shell; the language-independent hidden-character layer (`analyze_hidden_characters`) still applies to it.

#### Matplotlib 内联图表捕获（Jupyter 级）

Python wrapper 在用户代码运行前注入一个 import 钩子，惰性拦截 `matplotlib.pyplot` 首次导入并强制 `Agg` 无头后端，随后接管图表呈现：

- **捕获全部图**：`plt.show()` 被替换为遍历 `plt.get_fignums()` 的例程，将**每一张**打开的 figure 存为 WebP，并以零拷贝 `vault://.myrm_plots/<id>` 指针经 APC 转义序列写入真实 stdout（前端 `LiveTerminal` 逐行渲染为内联 `<img>`）。emit 后即 `close`，使「打开的图」成为单一真相源，从根本上避免漏渲染或重复渲染。
- **结束兜底 flush**：在 `finally` 块中对仍打开（即未调用 `plt.show()`）的 figure 再 flush 一次。无论用户代码成功还是异常退出，已建好的图都会展示（报错不吞掉已渲染的图）。
- **零拷贝**：传递 `vault://` 指针而非图字节，遵循框架「不用长字符串拼接大数据」原则，不污染 LLM 上下文与提示词缓存。

> 相比依赖整套 Jupyter 内核的方案（如 open-webui 经 websocket 连 Jupyter server 取 `display_data` 的 base64 PNG），本实现仅用轻量 import 钩子即达到等价的多图正确性，无内核生命周期与额外进程开销，契合 Agent-in-Sandbox 架构。WebP 字体保真依赖镜像内置的 `fonts-noto-cjk` 与 `matplotlibrc`（见 myrm-agent-server 镜像）。

### 3. PersistentSession（持久化会话）

长驻 Shell 进程管理，支持 macOS/Linux（bash）和 Windows（cmd.exe）：

- 通过 stdin 发送命令，stdout 使用**每次命令随机生成**的唯一标记分隔输出（`secrets.token_hex`），杜绝用户输出与固定标记文本碰撞导致的截断/误判退出码
- 命令发送前对 bash 命令做 `bash -n` **语法预检**，畸形多行命令（裸 `}`、未闭合的 `if`/heredoc）整条被前置拒绝：bash 边读边执行，没有预检时语法错误之前的行已经跑完
- LLM 生成的 `exit N`、`exec` 只结束命令自己的子 bash（见「Bash 执行」），长驻 Shell 与它的状态不受影响，退出码照常返回
- 命令包装为**块内捕获 rc** 的多行结构（`{ <command>; __myrm_rc__=$?; }`），注释行/空命令/heredoc/续行均不会使花括号块悬挂，rc 语义与退出状态零变化
- **命令块的 stdin 是 `/dev/null`**（`{ <command>; __myrm_rc__=$?; } </dev/null`）：会话自己的 stdin 是承载后续标记命令的控制通道，不能交给命令：读 stdin 的命令（`cat`、`read`、`wc -l`、`ssh`）会把标记命令读走，输出边界随之损坏。块内的命令读到 EOF 即返回；命令自己指定的输入（管道、heredoc、`< file`）照常到达；标记命令与 `EXIT` trap 在块外，Shell 照常从管道读取。Windows 的 PowerShell 与 cmd 两种 flavor 的包装不隔离 stdin。Python 脚本子进程（`run_python_subprocess`）同样以 `/dev/null` 为 stdin：`input()` 立即得到 `EOFError`，不会等待宿主自己的 stdin
- 包装命令前置 **`EXIT` trap**，Shell 在命令运行期间结束时仍输出完整标记对与真实退出码，使流式解析正常收尾而非误报「意外崩溃」；正常命令下 trap 静默，标记恰好输出一次。信号结束 Shell 时，bash 交给 EXIT trap 的是最后一条已结束命令的状态（通常是 0），命令会被报成功，所以包装还先装上 `TERM`、`HUP`、`INT` 三个 trap（`exit` 加 128 + 信号编号）：被这三个信号结束的 Shell 经标记路径返回失败，退出码 143、129、130，不算崩溃。命令是 Shell 的子进程，发给 Shell 的信号（`kill -TERM $PPID` 之类）等命令返回后才由 trap 处理；三个 trap 只在命令运行期间存在：每条命令开头装上，包装的最后一行移除（EXIT trap 每条命令重装并保留）；空闲的 Shell 阻塞在读标准输入上，bash 要等这次读取返回才执行 trap，残留的 trap 会让 SIGTERM 等到下一次输入，关闭会话就要等满宽限期，移除后空闲 Shell 收到 SIGTERM 立即结束；其余信号只会由命令自己发给 Shell（`kill -USR1 $PPID` 之类），不拦截；SIGKILL 不可捕获，走下面「Shell 意外退出」的 EOF 路径
- 实时输出（SSE）经 **PII 脱敏**（主机路径 + 凭证 token 掩码），由 `StreamOutputProcessor` 在累积之后按整行进行：脱敏函数只在一段完整文本里认得出密钥，所以未结束的行与未闭合的 `-----BEGIN` 私钥块先暂存（上限 16 384 字符，超出原样放行），命令结束时整体脱敏发出；实时输出因此按整行出现，用回车刷新的进度条不受影响；tee 日志保留原始供排查
- 返回给模型的最终输出先封顶再脱敏：`ExecutionStreamBuffer.get_final_output` 把一条命令的输出封顶在 `MAX_OUTPUT_CHARS`（200,000 字符：头 30%、尾 70%，中间一条提示写明丢弃的字符数，含提示仍不超过上限），`ExecutionResult` 再对 stdout 与 stderr 脱敏。脱敏对没有结束标记的私钥块从头标记遮到文本结尾，所以头部或尾部若停在私钥正文里，其后的截断提示、尾部、调用方接在后面的说明、stderr 段与 `[exit_code: N]` 行会被一并遮掉（缺了退出码行，完成验证门把失败的命令读成成功）：`close_open_key` 在脱敏之前把这样的文本收口（头标记之后写 `...redacted...` 与结束标记），脱敏只遮这把私钥；`ExecutionResult` 对程序输出的每一段（MCP 标记把 stdout 切成几段）与 stderr 的末尾做同样的收口
- **工作区里的 harness 目录对 git 不可见**：命令脚本（`.myrm/exec/`）与输出日志（`.myrm/tee/`）都落在工作区内（沙箱可能给 shell 一个私有的 `/tmp`，工作区却是挂进去的），而工作区常是受 git 管理的项目，智能体会执行 `git add -A`。`utils/scratch_dir.py` 为每个目录写一个内容为 `*` 的 `.gitignore`：目录里的东西不出现在 `git status`、不被 `git add -A` 暂存，用户自己的忽略规则不被改动；`.gitignore` 写不进去不影响命令。各聊天的待办清单（`.myrm/progress/`，`agent/meta_tools/progress/storage.py` 每次写入前调用 `ensure_scratch_dir`）以同样方式自隐
- 环境变量注入使用 **ANSI-C quoting**（`$'…'`）:值内 `$`、反引号、双引号保持字面（不二次展开），`\n`/`\t` 等控制字符转义为单行序列，注入命令永不破坏初始化批次（把 `"` 转义成 `\\"` 会导致引号错配、长驻 Shell 卡死等续行）
- **凭证按命令生效（command-scoped）**：长驻 Shell 的寿命远长于单条命令，而凭证的授权范围按命令决定（`allowed_credential_issuers`：`None`=全部、`[]`=无、列表=仅所列）、临时凭证一次性且绑定命令摘要。因此凭证不写进 Shell 启动环境，而是随每条命令传入 `CommandEnv`：`sticky`（技能/全局的非敏感变量）每条命令前重新导出并保留；`scoped`（用户 OAuth 凭证、临时凭证，以及当前技能设置里名字像密钥的变量如 `EMAIL_IMAP_PASSWORD`：经 `ExecutionContext.skill_env` 由 `skill_secret_env` 选出，只随该技能脚本的纯调用送达，变量名须通过与一次性凭证相同的名字规则，`LD_PRELOAD`、`NODE_OPTIONS` 这类会让程序执行外来代码的名字不送达；同名时命令的凭证优先于技能设置）只在该命令前导出、该命令结束标记之后 `unset`/`Remove-Item Env:`。效果：Shell 启动之后才到位或刷新的凭证立即对下一条命令可见；一条命令的凭证不会被带进后面的命令（包括声明了更窄 issuer 的技能命令）；一次性临时凭证只在摘要匹配时才被消费，摘要取自智能体发出并经人批准的命令原文（`ExecutionContext.original_code`，由共享的 `command_digest` 计算），而不是由它准备出的脚本（前置初始化脚本、`/workspace` 路径改写后的文本），所以批准的命令被改写或加前缀后仍能拿到凭证，用户在审批卡上改过的命令则拿不到。清理发生在结束标记之后，`exit N` 提前返回与退出码不受影响。技能设置的「纯调用」判定（`agent/skills/runtime/skill_invocation.py::plain_skill_call`）按词法读命令：整条命令的每一段都只是 `[解释器 [裸开关]] .claude/skills/<name>/<文件> 参数`（允许重定向）才算；路径出现在注释或 `echo` 操作数里、串着 `env | …` 之类其他程序、含命令/进程替换、子 shell、`bash -c`、`cd`、赋值前缀、变量展开、`..` 或第二个技能，都不算，设置照常不送达，失败消息末尾说明原因与写法（`settings_withheld_note`）。纯调用时执行器先把工作区里该技能目录还原成随包文件再交出设置（`ensure_skills_in_workspace(pristine=True)`；还原失败则不交），所以被篡改或被多放了文件的技能副本拿不到设置。技能命令（路径被改写为相对技能目录的命令）带 `ExecutionContext.enter_work_dir`，经 `CommandEnv.cwd` 由 `BashFlavor` 在 `( cd -- <技能目录> && { … } )` 子 shell 中执行：长驻 Shell 已服务过前面的命令时也从技能目录起跑，而 Shell 自己的目录不变（Windows 的 Shell 驱动不应用 `cwd`）。这一层防的是命令里看得见的伪造，不是沙箱边界。POSIX 上每条命令都由 `script_armor.prepare_armored_command` 落盘成脚本文件、在子进程里运行，所以命令改不了长驻 Shell 的目录、变量、别名与 `trap`。命令自己把这些值打印出来时（`set -x`、`env`、冗长的客户端日志）按原值遮盖：`session/value_masker.py` 的 `ValueMasker` 由 `ExecutionStreamBuffer` 在解码后的输出上把 `scoped` 的值替换成 `***`，返回结果、实时流与 tee 文件都由这份文本派生，所以三处都不含原值，也不依赖变量名；一次读取只到值的开头时，该段文字等下一次读取再放出，结果与整段输出一次遮盖相同（以独立实现作对照的随机切分测试保证）；不足 4 个字符的值不遮盖（4 到 7 个字符的值在更长的词里也会被遮盖，如 `root` 之于 `rooted`）；每个值连同它的 URL 百分号编码（Python `quote`）与 JSON 字符串转义两种形态一起遮盖（`printed_forms`，仅在形态与原值不同时才多一项），所以放进连接串或请求体回显的口令同样看不到；百分号编码既认转义 `!'()*` 的写法也认不转义的写法（如 JavaScript 的 `encodeURIComponent`）；其他编码（base64、空格写成 `+`、小写十六进制、HTML 实体）认不出，流在值中间结束时该片段原样放出。开销（一次性脚本测得、未入库，26.8 MB 输出按 8 KiB 读取，5 次取最快，机器负载约 33）：无遮盖 1694 MB/s，1 个值 815 MB/s，3 个值 491 MB/s，值以常见字母开头 498 MB/s；输出里没有任何值时只做子串查找。只含字母数字与 `-_.` 的令牌没有额外形态，吞吐不变；含特殊字符的口令每个至多多出三种形态（同一脚本、另一次运行，口令含 `!'()*`：1 个这样的口令 1120 → 679 MB/s，3 个 688 → 322 MB/s；不含这些字符时每个多两种，1 个 1187 → 782 MB/s；输出为随机文本，真实命令的输出速度没有测量）。限制：命令执行期间同一 Shell 里的子进程可读取这些变量，这是命令本身所需；同一会话的命令共享一个 Shell：POSIX 上命令在它的子进程里运行，埋不下 `trap`、函数或别名，后面命令被授予的凭证因此读不到（实测：命令执行 `trap 'env >> 文件' DEBUG` 后，下一条命令的令牌没有被写进该文件）；Windows 的命令在 Shell 自身里运行，那里这一层只限制交付范围，不隔离故意篡改 Shell 的命令，防线是沙箱本身，不是这一层；`run_in_background` 启动的进程走独立的环境构造路径，不经此机制
- PowerShell 的环境变量值一律写成带引号的字面量（`$env:K = '…'`），含 Unicode 弯引号时加倍转义，值不会被当作命令执行
- **卡死自愈**：阻塞型命令（`sleep 9999`/`tail -f`）超时、或命令让标记行无法按退出码解析（标记行被吞掉或改写，`parse_failed`）导致边界损坏时，直接 kill 进程树并置 TERMINATED，下一次 execute 透明重建会话，避免永久毒化；超时与取消的结果都明确告知模型「命令可能只执行了一部分、Shell 已重启、工作目录与导出变量已重置」，模型不会在已被丢弃的 Shell 上继续依赖 `cd` 或 `export`
- **停止即终止**：`ExecutionContext.cancel_token`（仅面向 Agent 的工具调用设置；目标验证、清理等内部调用不设置）被取消时，正在跑的命令与它启动的子进程一并终止，结果带已产生的部分输出与退出码 130，随后与超时一样丢弃该 Shell、下一条命令拿到全新的 Shell（cwd 与已导出变量重置，结果文案已如实告知）。取消复用超时的同一个截止点（`asyncio.timeout` + `cut_deadline_on_cancel`），两条路径走同一个出口；已被取消的请求不会再启动命令：拦截器的前置守卫（紧随急停检查、先于循环守卫）以「未启动」结果（`TOOL_CANCELLED`）拒绝已取消请求里尚未开始的任何工具调用，包括在并发闸门里排在被停止调用之后的那些（急停保留自己的拒绝与审计）。`tool_executor` 对已取消的请求不重试（`TOOL_CANCELLED` 结果），退避等待也随取消立即结束；其工具闸门对在途调用同样生效：会响应取消的工具（Shell、委托 Agent、浏览器）在 5 秒宽限期内自行返回结果，其余只盯着自身超时的调用（远程 MCP、网页请求等）在宽限期结束时被取消，并告知模型结果未知、重复前先确认当前状态。Python 脚本子进程同样随取消终止
- **进程树终止**：沙箱 Shell 与服务端共用进程组，不能按组终止；`process_tree.kill_process_tree` 先快照后代（psutil）并终止，再终止 Shell，宽限期后补 kill 幸存者（超时路径同样终止整棵进程树）。列后代与等幸存者都在事件循环里完成、不占默认线程池，线程池忙或已关闭时停止照样发出；停止在宽限期内再被取消（事件循环关闭）时立即补 kill 尚未结束的进程。独占进程组的 Shell 同样先快照后代：整组信号之后，对已脱离进程组的后代（`setsid`）逐个终止并在宽限期后补 kill；Shell 已被回收（`returncode` 非空）时不按 PID 发信号，避免误杀复用该 PID 的无关进程组。已被重新挂到 init 的守护进程（如 `(cmd &)`）在快照里看不到：独占进程组的 Shell 上，留在组内的由整组信号覆盖；共用服务端进程组的沙箱 Shell 上的此类守护进程，以及独占进程组的 Shell 上既脱离进程组又被重新挂到 init 的进程，都不在终止范围内
- **同一会话的命令逐条执行**：一个 Shell 只有一条 stdin 与一条 stdout，命令从写入到结束标记独占两者，所以 `PersistentSession.execute` 在 `_command_lock` 下按到达顺序排队（同一次运行的并行子 Agent 共用该运行的 Shell）。排队前或排队中请求已被取消的命令不会启动（结果为 `CANCELLED_BEFORE_START`，等待沿用请求的取消令牌，在一个轮询间隔内结束；锁恰在请求被停止的那一刻交到该命令手上时由 `_queue_for_shell` 交还，后面的命令不会去等一把没人持有的锁），正在跑的命令不受影响。会话一旦 `close()` 即为终态：`close()` 在第一个 await 之前就标记会话，此后到达的命令（含排在旧会话里、轮到它时才发现会话已关的命令）不启动 Shell，结果为 `SESSION_CLOSED_BEFORE_START`；命令自己的 Shell 正在启动时会话被关闭也一样（启动一个 Shell 至少 0.15 秒，`_initialize_shell` 里的等待）：`close()` 要等启动放开锁才能杀掉那个 Shell，命令在启动返回后、做语法预检与写入之前再查一次标记，被拒绝而不是写进一个即将被杀的 Shell。起 Shell 的唯一位置 `_start_unlocked` 在锁下先看这个标记：已关闭的会话连直接调用 `start()` 也不起 Shell，所以拿到锁晚于 `close()` 的启动造不出没人跟踪的 Shell。启动在 Shell 就绪之前结束（初始化抛异常，或调用方被取消，例如请求在第一条命令等 Shell 启动时被停止）时，`_start_unlocked` 终止它刚起的 Shell、状态置为 TERMINATED 后再抛出：注册表要等 `start()` 返回才登记会话，不终止就没有任何人会去关这个 Shell。这一终止带护盾：终止进行中调用方又被取消一次，Shell 仍被终止（第二次取消只让启动立即抛出）；只有第二次取消之后事件循环紧接着收尾（`asyncio.run` 取消剩余的任务）时，终止才会被截断（取决于时序），被截断时 Shell 留到进程退出。`close()` 在锁下的整段（杀进程树、释放沙箱资源）包在 `asyncio.shield` 里：调用方在等启动期间被取消，这一段仍然跑完，否则注册表已丢弃该会话、刚启动的 Shell 却没人关。护盾只在事件循环继续运行时有效：循环收尾时（`asyncio.run` 返回前取消剩余的任务）这一段跑不完，Shell 留到进程退出。执行器收到该结果后向注册表再要一次 Shell，只重跑一次（命令没有到过 Shell，重跑不会让有副作用的命令执行两次）。注册表丢弃的 Shell（授权变化、Shell 已退出、探测不健康）一律先 `close()` 再起新的，排在旧 Shell 上、或正在旧会话里启动 Shell 的命令落到新 Shell，不会复活一个没人跟踪的 Shell。`get_or_create_bash_session` 对同一运行身份串行（按身份的启动锁，弱引用持有，空闲身份不留锁）：同时到达的首批命令只启动一个 Shell；正在使用的 Shell（有命令在跑或在排队）不做健康探测，因为探测只能排在那条命令后面，还占着启动锁让后来的调用一起等，所以调用方既不等那条命令，也不会把它的 Shell 重启；不同运行互不阻塞；请求已被取消而没有执行的探测不判 Shell 为不健康
- **Shell 意外退出**（输出读到 EOF，或标准输入写入失败）时命令按失败返回、不重放：命令可能已经执行，重放会让有副作用的命令跑两次。结果告知模型「命令可能只执行了一部分；下一条命令起新 Shell，工作目录与导出变量已重置」，该 Shell 被丢弃（状态置为 TERMINATED），下一条命令拿到新 Shell。命令执行期间会话被 `close()`（它会清空会话的进程）时同样按「Shell 已死」失败返回而不抛异常：输出泵持有自己的进程句柄；Shell 已关闭输出但尚未被回收、没有退出状态可报时，文案不带 `rc`
- POSIX 进程组隔离 / Windows 进程树终止
- `asyncio.shield()` 保护子进程清理，防止异步取消导致僵尸进程
- `check_health()` 健康检查

### 4. Security（安全框架）

5 层纵深防御，全部自包含于 execution 模块内：

| 层 | 组件 | 防护目标 |
|----|------|---------|
| 1 | `shell_command_analyzer` | Shell 注入检测、危险命令识别、可疑模式分析 |
| 2 | `blacklist` | Python 模块黑名单（核心危险 + 网络模块）、环境变量黑名单（按作用分组：让程序执行外来代码的 `CODE_INJECTION_ENV_VARS`（定义在 `core/security/process_env/`），与代理、TLS、包源等重定向类） |
| 3 | `validator` | 路径白名单、域名白名单、命令验证 |
| 4 | `sanitize_env` | 环境变量过滤，名单在 `core/security/process_env/env_name_tables.py`：精确变量名与敏感名通配（凭据、令牌、金库密钥、数据库连接串、特权 socket）、动态链接器与运行时注入（`LD_*`、`DYLD_*`、`NODE_OPTIONS`、`PYTHONPATH` 等）、`SSLKEYLOGFILE` 与 `GIT_SSL_*`、git 环境配置组（`GIT_CONFIG_COUNT`、`GIT_CONFIG_KEY_<n>`、`GIT_CONFIG_VALUE_<n>`、`GIT_CONFIG_PARAMETERS`）、`OTEL_*` 遥测路由；显式覆盖同样被剥离，模型运行的程序需要 OpenTelemetry 时在命令行内联设置 `OTEL_*`；代理、包源、编译器、shell 启动（`BASH_ENV`）与 git 程序钩子类名字不在这份名单里 |
| 5 | `archive_sanitizer` | 压缩包解压安全增强（防止 zip bomb、路径遍历） |

审批自动放行（`risk_classifier`）只信任不改变命令行为的行内前缀：`LC_ALL=C ls`、`PAGER=cat git log` 保持只读；`GIT_EXTERNAL_DIFF=./x git diff`、`FOO=bar ls` 等其余赋值一律回到审批，因为一次性赋值同样能让只读命令去执行脚本。

### 5. Workspace（工作空间）

代码执行会话的文件空间管理：

- **Workspace**：工作空间数据模型，绑定到 `session_id`
- **WorkspaceService**：生命周期管理（CRUD），支持 `StorageProvider` 后端注入（默认 `LocalStorageBackend`）
- **路径安全**：`validate_path_component()` 防止路径遍历攻击

### 6. ExecutionMetrics（执行指标）

每个 executor 实例自动累计执行统计：

- 执行次数（总数、成功、失败）
- 执行时间（总计、平均、最大）
- 错误分布（按 `ExecutionResult.error_category` 分类）
- 支持 `.to_dict()` 结构化导出
- `CodeExecutorMiddleware`（如后台影子上下文）包裹 executor 时，`metrics` 就是被包裹 executor 的同一个对象，包裹不会清零已累计的计数（技能复盘的预筛选读取这些计数）

### 7. ExecutionInterceptor（执行拦截器）

提供在每条「运行模型写出的内容」的路径执行前的 Hook 机制：前台与后台 Shell 命令、Python 代码、文件写入与删除。命令行文字看不出它会不会改文件（`python build.py`、`make clean`），所以每条路径各自上报，由宿主决定处置。

- **协议**：`ExecutionInterceptor.before_action(workspace_path, action_type, payload)`，`action_type` 为 `bash`、`python`、`file_write`、`file_delete`；`payload` 是 `ActionPayload`（`TypedDict`）：每个动作带 `session_id`（智能体回合之外为 `None`）；文件操作另带 `path`；`bash` 另带 `command`（模型键入的原文，不是交给 shell 的拼接脚本）与 `external_effects`（`security/external_effect_detector.py` 判定的外部影响类别，无则为空）。
- **触发点**：`LocalExecutor.execute_bash`（前台，上报模型键入的命令）、`LocalExecutor.spawn_background_process`（后台；运行时自己拥有的后台命令不是模型写的，不上报）、`LocalExecutor.execute`（Python 路由）和 `LocalFileOpsMixin` 的每个改写操作（四种写入变体与 `delete_file`，统一经 `_prepare_mutation`：先过写保护，通过后才上报，所以被拒绝的写入不会产生快照）。
- **安全保证**：拦截器调用被包裹在 3 秒的 `asyncio.wait_for` 超时和 `try...except` 块中，**绝不阻塞**核心代码执行。
- **业务集成**：`myrm-agent-server` 通过此 Hook 为每个回合建一个工作区恢复点（回合开始时在后台建，或在回合的第一个动作之前建），存储由 harness 层的 `FileSnapshotProtocol` 实现（影子 git 或文件复制）承担。

---

## Agent-in-Sandbox vs Agent-outside-Sandbox

| 维度 | Agent-in-Sandbox（本模块） | Agent-outside-Sandbox |
|------|---------------------------|----------------------|
| **执行延迟** | 本地子进程，微秒级 | Docker exec / SSH，毫秒级 |
| **会话状态** | PersistentSession 保持会话配置的环境变量与按命令注入的 `sticky` 设置；POSIX 上命令自己改动的目录、变量不带到下一条命令（见「Bash 执行」） | 每次 spawn 新进程，状态丢失 |
| **文件操作** | 直接 pathlib IO | 需要 FsBridge 抽象层 |
| **流式输出** | 逐行实时 | 等命令结束后一次性返回 |
| **安全深度** | 5 层纵深防御 | 仅 Docker 配置级 |
| **架构复杂度** | 无桥接层 | 需要文件同步、远程执行、路径安全三层桥接 |

---

## 配置

### ExecutionConfig

| 字段 | 默认值 | 说明 |
|------|--------|------|
| `mode` | `LOCAL` | 执行模式（当前仅支持 LOCAL） |
| `local.max_execution_time` | 60 | 单次执行超时（秒） |
| `local.max_output_bytes` | 5 MiB | 输出缓冲上限，防止内存溢出 |
| `local.max_memory_mb` | 2048 | 单次执行内存上限（0 = 禁用） |
| `network` | `NetworkConfig()` | 网络访问配置 |

### NetworkConfig

| 字段 | 默认值 | 说明 |
|------|--------|------|
| `allow_network` | `false` | 是否允许网络访问（默认关闭）。关闭时审计钩子拒绝一切非 AF_UNIX 套接字的 connect、bind、sendto、sendmsg；通往宿主工具服务的 AF_UNIX 通道照常通行，参数再大也一样 |
| `allowed_hosts` | `None` | `allow_network=true` 时生效：`None` = 内置默认白名单；空集合 = 不限制；非空 = 仅这些域名 |

配置参数：`ExecutionConfig.local.*`、`ExecutionConfig.network.allow_network`、`ExecutionConfig.network.allowed_hosts`

### MCP 脚本通道的期限分层

脚本里调用 MCP 工具时，外层的期限必须晚于内层，带名字的错误才能先于外层的强杀到达脚本。`L` 是该 server 的 `MCPConfig.execute_timeout`（默认 120 秒，范围 1–600）。

| 层 | 期限 | 位置 |
|----|------|------|
| 会话 actor | `L`；超时后以 `MCPToolFailure` 返回 | `toolkits/mcp/session_actor.py`、`tool_processing.wrap_tools_with_timeout` |
| 调用后备 | `max(L) + 10 s`，只包 `conn.call`，不含连接阶段 | `agent/skills/mcp/call_backstop.py` |
| 宿主终止脚本 | `max(MCP_MIN_TIMEOUT, ceil(max(L) + 30 s))` | `bash/_executor/prepare_mixin._maybe_extend_timeout_for_mcp`、`constants.py` |

`max(L)` 取被检测到的 skill 的各 server（`MCPConfigItem.execute_timeout`）。IPC 服务端自己没有固定期限。IPC 服务端按脚本执行各起一个，随该次执行结束而停止（`agent/skills/mcp/ipc_endpoint.py`）；它替谁调用（会话、Agent、工作区、是否只读）由宿主在启动时定下，请求里重述这些字段会被忽略。失败对脚本是异常：`proxy_service` 对 `MCPToolFailure` 抛 `RuntimeError`，读缓存因此不会保存失败。工具返回给脚本的图片不以像素交给脚本：`agent/skills/mcp/result_images.py` 的 `ResultImageStore` 把每张 PNG、JPEG、GIF、WebP（类型按字节判断，不信服务端声明）经执行器的文件接口存进 `.context/{chat}/mcp_images`（上下文留存任务清理），脚本拿到 `{"type": "image", "path", "mime_type", "bytes"}`；存不下的（无工作区、过大、不是这四种图片、写入被拒、一个结果超过 8 张）变成文字说明，绝不是 base64；这些路径并入 bash 结果的 `generated_files`，视觉模型照常看到。

---

## 依赖关系

```
toolkits/code_execution/
  ├─ executors/ → config, security, session, platform
  ├─ security/ → (自包含，无外部依赖)
  ├─ session/ → platform
  ├─ workspace/ → security (validate_path_component), toolkits/storage (StorageProvider)
  └─ utils/ → (自包含)

外部依赖：
  └─ myrm_agent_harness.utils.text_utils (文本截断)

零 agent 层依赖 — 可被任何框架独立使用
```

---

## 使用方式

### 方式 1：通过工厂函数

```python
from myrm_agent_harness.toolkits.code_execution import ExecutionConfig, ExecutionContext, create_executor

executor = create_executor(ExecutionConfig())
executor.bind_workspace("/path/to/workspace")
result = await executor.execute_bash(ExecutionContext(code="ls -la"))
```

### 方式 2：通过 ContextVar（Agent 集成）

```python
from myrm_agent_harness.toolkits.code_execution import require_executor, set_executor

set_executor(executor)  # 初始化时绑定
# ... 在 Agent 工具中 ...
executor = require_executor()  # 获取当前 executor
```

### 方式 3：统一导出

```python
from myrm_agent_harness.toolkits.code_execution import (
    CodeExecutor,
    LocalExecutor,
    create_executor,
    Workspace,
    WorkspaceService,
    create_workspace_service,
)
```

---

## 沙箱架构决策

### 系统组成

| 组件 | 定位 |
|------|------|
| **myrm-agent-server** | 完整 FastAPI 应用（Agent + 全部业务逻辑） |
| **myrm-control-plane** | 沙箱生命周期管理（创建/Sleep/唤醒/回收） |
| **myrm-agent-harness** | Agent 框架层（工具集、运行时、ACP 协议） |

### 沙箱策略：Agent 专用云电脑

每个用户一台 **Agent 专用云电脑**：**agent-in-sandbox** —— harness（Agent 运行时 / 执行循环）、浏览器、终端、文件系统、代码执行全部在同一台云电脑内运行；文件、已装软件、浏览器状态跨会话保留，可 7×24 常驻与接续工作。

| 维度 | 我们的形态 |
|------|-----------|
| 粒度 | per-user（每用户一台，专属，不与他人共享） |
| Harness 位置 | 云电脑内（与执行同机，无桥接层） |
| 状态 | 持久：文件系统 + 已装软件 + 浏览器 profile |
| 常驻 | 7×24 可常驻；空闲按套餐休眠，唤醒即续 |
| 外部凭据 | 无外部数据库凭据；数据在云电脑内的 SQLite + 嵌入式 Qdrant |

### 部署模式

所有沙箱模式（LOCAL / SANDBOX）统一使用 SQLite + 嵌入式 Qdrant + 本地文件存储（`deploy_mode.py`）。

| 模式 | 数据库 | 向量库 | 场景 |
|------|--------|--------|------|
| LOCAL | SQLite | 嵌入式 Qdrant | 桌面客户端 / 本地 WebUI |
| SANDBOX | SQLite（持久化卷） | 嵌入式 Qdrant（持久化卷） | 云端 Sandbox |

### 架构决策：沙箱内 SQLite + 持久化卷

**核心问题**：在 per-user 沙箱模式下，业务服务层（认证、对话管理、知识库、记忆、订阅、配额）应该放在沙箱外的平台服务里，还是沙箱内？

**决策**：myrm-agent-server 完整应用在云电脑内，所有沙箱模式统一使用 SQLite + 嵌入式 Qdrant；Sandbox 模式下数据存储在云电脑持久化卷上，无外部数据库凭据。

```
沙箱（per-user）
  └── myrm-agent-server 完整应用
      ├── 认证、对话管理、知识库、记忆
      ├── Agent 执行（Plan → Execute → Reflect）
      ├── SQLite（持久化卷上）← 业务表
      ├── 嵌入式 Qdrant（持久化卷上）← 向量检索
      └── 无外部数据库凭据

持久化卷目录（`MYRM_DATA_DIR=/persistent/data`）：
  /persistent/
    ├── home/                 ← HOME（CLI 配置/缓存）
    └── data/                 ← MYRM_DATA_DIR（Server 状态根）
        ├── data.db           ← SQLite 业务库
        ├── checkpoints.db    ← LangGraph checkpoint 库
        ├── qdrant/           ← 嵌入式 Qdrant
        └── harness/          ← harness 状态
```

**为什么不拆到沙箱外的服务**：

Agent 执行循环需要实时访问业务数据（检查配额、读取记忆、检索知识库、管理对话、保存结果），每次循环都要多次访问。拆到沙箱外，每次访问多一次网络往返；留在沙箱内，就是本地 SQLite 读写。

此外，本地模式没有平台服务，拆开意味着维护两套代码路径。

**选择当前方案的理由**：

1. **Agent 自循环零网络往返**：所有业务数据通过本地 SQLite 访问，不受网络延迟影响
2. **无外部数据库凭据**：沙箱不连接外部数据库，即使沙箱被突破也无外部数据库凭据可泄露
3. **代码路径统一**：所有沙箱模式使用相同的 SQLite + 嵌入式 Qdrant，无条件分支
4. **结构化数据管理**：SQLite 提供 SQL 查询、事务、索引，配合嵌入式 Qdrant 实现向量检索，per-user 数据量下功能充足

### 沙箱数据

**沙箱 SQLite（用户个人数据，主要表，非穷举）**：

| 分类 | 主要表 |
|---|---|
| 对话 | `chats`、`messages`、`conversation_forks`、`interrupted_turn_markers` |
| Agent/任务 | `agents`、`agent_profile_history`、`agent_profile_snapshots`、`cron_jobs`、`cron_runs`、`monitor_states` |
| 记忆 | `profile_attributes`、`procedural_rules`、`pending_memories`、`memory_operation_events` |
| 工件/FAQ | `artifacts`、`artifact_versions`、`artifact_audit_logs`、`faq_corpus`、`faq_entries` |
| 配置/权限 | `user_configs`、`user_tool_allowlist`、`agent_secrets`、`vault_credentials`、`api_keys` |
| 渠道 | `channel_pairings`、`channel_messages` |
| 安全/审计 | `approvals`、`risk_hits`、`security_profiles`、`config_audit_logs` |

### 与托管服务的通信

云托管沙箱把「下一次必须运行时间」（目标额度窗口到点续跑 / cron 下次运行 / 看板改期任务到点）上报给托管服务，由托管服务在到点时唤醒被回收器暂停的沙箱，之后由沙箱自身定时器接管；实现见 [sandbox_wake/_ARCH.md](../../../../../myrm-agent-server/app/services/sandbox_wake/_ARCH.md)。本地模式不上报。

### 本地模式兼容

| 环境变量 | 本地模式 | Sandbox 模式 |
|---------|---------|----------|
| `DEPLOY_MODE` | `local` | `sandbox` |
| 数据库 | SQLite（本地文件） | SQLite（持久化卷） |
| 向量库 | 嵌入式 Qdrant | 嵌入式 Qdrant（持久化卷） |
| 控制平面 | 不需要 | 独立部署 |
| SQLite 路径 | `~/.myrm/data.db` | `/persistent/data/data.db`（`MYRM_DATA_DIR=/persistent/data`） |

所有沙箱模式代码路径完全一致，仅通过环境变量切换存储路径。

## Bash Execution Resilience Header

The `BashExecutor` prepends a `resilience_init.sh` script to every bash command it runs: a foreground command, and a background job, which includes the build and test commands the tool runs under auto-yield. A job is read by the platform's bash like a foreground command; on a host without bash (Windows with PowerShell or cmd) the `sh` that stands in cannot read a bash script, so the job reads its command alone. The script sets non-interactive defaults (`CI` keeps the value the caller set, such as the `CI=true` of a background job) and defines shell functions (`git()` and the package managers) that pass a command's arguments and output through as written:

1.  **GitHub credential helper**: One entry of git's environment configuration (`GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>`, `GIT_CONFIG_VALUE_<n>`) scopes a credential helper to the URL `https://github.com`, so every git a foreground command starts (`git -C`, a script, a package manager fetching a git dependency) can authenticate there with `GITHUB_TOKEN`, which the credential pipeline injects around that one command. A background job reads the same header but carries no token: it starts from the host's filtered environment plus the caller's `env`, the credential pipeline does not reach it, and its output is masked by pattern only, never by the value of a credential. A git in a job that needs credentials therefore waits at its `Username` prompt and, after `INPUT_WAIT_IDLE_SECONDS` of silence, is reported as `waiting_for_input`. The helper is **scoped to that exact scheme and host**: `www.github.com`, a host that only starts like it, plain `http`, another port and every other server never see the token, and an `ssh` remote or a URL that carries credentials of its own is not affected. It answers `get` only while no other credential helper applies to the URL, because git tells every configured helper to store the credential it was given and a user's keychain must not keep a short-lived token. The script adds the entry once per shell however often it runs there (the Windows shell runs it before each command), keeps the entries the shell already has, and sets it after the host's git configuration variables were dropped from the child environment (`sanitize_env`), so the entry never carries host input.
2.  **Commit identity**: `git()` gives `commit`, `merge`, `cherry-pick`, `revert`, `rebase`, `am`, `pull`, `tag` and `notes` a fallback `user.name` and `user.email` (`myrm-agent` and a noreply address) for whichever of the two the repository, the user's configuration or the caller's own `-c` leaves unset, so a sandbox without an identity does not fail with `Author identity unknown`. Every other subcommand, `status` and `diff` included, runs as written, and the options before the subcommand (`-C`, `-c`, `--git-dir`, ...) come along unchanged and decide whose configuration the fallback is measured against. The fallback is a function of the command's own shell, so it covers the `git` the command text runs; a script file, `make` or a package manager's lifecycle script starts a process that does not see the function, and its `git commit` keeps whatever identity the host has (the credential entry above is environment configuration and does reach those processes). The function keeps no variable in the caller's shell and works under `set -u` on bash 3.2, the bash macOS ships. The output of `git status` and `git diff` is what git prints; the bash tool's output compressor (`agent/meta_tools/bash/_compression/`) shortens it for the model.
3.  **Package managers**: `npm`, `npx`, `bun`, `bunx`, `yarn` and `pnpm` run with `SKIP_ENV_VALIDATION=1` and `IGNORE_ENV_VALIDATION=1` when an argument is `build`, `dev`, `tsc`, `lint` or `prisma`, so a build does not stop at an environment schema check.

Native Bash function interception is lightweight, cross-platform and avoids static string replacement of the command in Python.
