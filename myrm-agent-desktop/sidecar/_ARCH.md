# sidecar 模块架构

[INPUT]
- myrm-agent-server/app/main.py（POS: Python 后端入口）
- myrm-agent-server/app/、构建所用解释器里已安装的 harness 包（POS: 随包模块清单的来源）
- 构建所用解释器里已安装的 `pydantic-monty-runtime` 的 worker 可执行文件（POS: agent 浏览器脚本沙箱的运行时，随包携带）
- Windows 构建所用解释器里已安装的 `pywinpty` 包目录（POS: 交互终端的伪控制台，其原生文件随包携带）

[OUTPUT]
- src-tauri/binaries/myrmagent-backend/（PyInstaller one-folder 目录：入口可执行文件 + `_internal/`）

[POS]
Sidecar **构建**入口（非运行时）。运行时进程管理在 src-tauri/src/runtime/。

## 架构概述

Tauri Desktop Sidecar 构建入口：PyInstaller（`--onedir`）把 Python 后端打成一个目录，由 Tauri `bundle.resources` 原样随安装包分发。

为什么是目录而不是单文件：`--onefile` 的可执行文件每次启动都要把整个载荷（数百 MB）解压到临时目录，这是冷启动耗时的主要来源；目录形态随安装包交付（macOS / Windows 安装时落盘，AppImage 为只读挂载），启动时不再解压载荷。Linux 的目录树放在 AppImage 的 `usr/share/<product>/` 而非资源目录 `usr/lib/<product>/`：linuxdeploy 会对 `usr/lib` 下每个 ELF 文件解析依赖并改写 RPATH，PyInstaller 目录树自带全部依赖库，解析必然失败（实测 `Could not find dependency: libswscale-…`），即便强行让它解析成功也会改写 357 个文件并多塞 216 MB 系统库；`usr/share` 不被扫描。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `build.py` | 核心 | Sidecar 构建入口（后端 PyInstaller） | ✅ |
| `bundle_inventory.py` | 核心 | 读源码树得出「必须随包」的第一方模块清单并生成 PyInstaller hook；登记有意不随包的渠道 SDK 与必须随包的第三方懒加载包（`LAZY_THIRD_PARTY_PACKAGES`）；产出领域技能工具脚本的 `--add-data`；列出 harness 按 `__file__` 读取的数据文件（`harness_data_files`：模型目录与分词表）；定位脚本沙箱的 worker（`installed_monty_worker`）并产出它与 Monty 客户端子模块的 PyInstaller 选项（`monty_options`）；Windows 构建另产出 pywinpty 的选项（`winpty_options`）并读出已安装包的原生文件清单（`winpty_native_files`）| ✅ |
| `bundle_verify.py` | 核心 | 打包后读回产物，与清单逐项对账（模块都在、第三方懒加载包都在、渠道 SDK 不在、工具脚本与 harness 数据文件在位、Monty 客户端模块在档且 worker 在位可执行；Windows 另核对 pywinpty 模块在档、已安装包的每个原生文件在 `_internal/winpty/` 里；macOS 另核对以文件形式随包的标准库扩展模块不超过 `MAX_STDLIB_EXTENSION_FILES`，见「macOS 解释器布局」），不一致则构建失败 | ✅ |
| `stdio_runtime_hook.py` | 辅助 | PyInstaller 运行期钩子：补齐缺失的标准流、把输出流改为 UTF-8，由 `build.py` 以 `--runtime-hook` 注入 | ✅ |
| `gc_runtime_hook.py` | 辅助 | PyInstaller 运行期钩子：入口导入整个 server 之前暂停循环 GC（省约 1s 的 full collection 暂停），由 server lifespan 的后台任务结束后经 `app.startup.gc_policy.settle_collection_after` 冻结启动堆并恢复；排在 stdio 钩子之后以 `--runtime-hook` 注入 | ✅ |
| `monty_runtime_hook.py` | 辅助 | PyInstaller 运行期钩子：入口导入 server 之前把 `MONTY_BIN` 指向包内 `_internal/monty_runtime/` 里的 worker，脚本沙箱的客户端据此启动它；排在 GC 钩子之后以 `--runtime-hook` 注入 | ✅ |

## 使用方法

```bash
python build.py
```

## 产出

输出至 `../src-tauri/binaries/myrmagent-backend/`（构建机平台决定形态，没有目标三元组后缀）：

| 组件 | macOS / Linux | Windows |
|------|---------------|---------|
| Python Backend 入口 | `myrmagent-backend/myrmagent-backend` | `myrmagent-backend/myrmagent-backend.exe` |
| 载荷 | `myrmagent-backend/_internal/` | `myrmagent-backend/_internal/` |

## 技术细节

- **后端入口**: `myrm-agent-server/app/main.py`
- **打包**: PyInstaller `--onedir`，并 `--add-data` 打入 `shared/config/provider_legacy_remap.json`（供 server provider remap）与 server 的随包数据（见下条）；工作文件落在临时目录，`binaries/` 下只有最终产物
- **随包数据**: PyInstaller 只归档 Python（`.py` 进 PYZ），server 里用 `Path(__file__)` 相对路径读的数据文件不会自己进包；冻结后 `__file__` 是 `_internal/app/…`，所以数据必须按源码布局镜像到包内同一相对路径。`build.py` 的 `SERVER_DATA` 逐项列出（`app/config/subagents`、`app/channels/i18n/locales`、`app/core/eval/fixtures`、`app/core/integrations/catalog/data`、`app/core/integrations/search_catalog/manifest.json`、`assets/`），`SERVER_DATA_NOT_SHIPPED` 登记有意不随包的路径与理由（WhatsApp bridge：它在自己的目录里 `npm install`、再用 PATH 上的 JavaScript 运行时启动，安装后的应用既没有可写目录也没有 Finder 的 PATH 上的 JavaScript 运行时；是否在桌面端提供 WhatsApp 是待定的产品决策；`app/startup/granian_log_config.json`：只有 `run.py` 在 `SERVER_MODE=granian` 时才把它交给 granian 命令，安装后的应用经 `app/main.py` 启动、从不运行 granian）。漏掉的后果是后端健康检查全绿、数据列表却是空的：技能、智能体模板、集成目录、搜索服务商全空，渠道文案显示成原始 key，且无任何报错。`test_desktop_sidecar_data.py` 钉住：用 `__file__` 拼路径的模块都登记了它读什么、读到的路径与 `app/`、`assets/` 下的每个数据文件都在包里或登记为不随包、没有模块用工作目录相对路径找随包数据；整壳烟测再对打包产物断言四个列表非空
- **随包模块**: PyInstaller 只归档 `import` 扫描能到达的模块，而渠道注册表（`app/channels/providers/registry.py`）按一张字符串表用 `importlib.import_module` 加载各 provider，没有任何代码 `import` 它们，于是它们不进包：构建、启动、`/health` 全部正常，26 种渠道类型里有 20 种在安装包里答 HTTP 400「unavailable」（v0.1.40 与当时的 main 的冻结后端实测）。`bundle_inventory.py` 不信任扫描：逐文件遍历 `app/` 与 harness 包（取构建所用解释器里**已安装**的那份，即 wheel 的内容）下的每个 `.py`，不依赖 `__init__.py`，跳过 `__pycache__` 与 `node_modules`，为每个顶层包写一个 `hook-<包名>.py`（`hiddenimports` 列出全部模块），经 `--additional-hooks-dir` 交给 PyInstaller，命令行长度不变；`--hidden-import myrm_agent_harness` 把 harness 包带进构建以触发它的 hook（server 的 hook 因入口脚本 `import app...` 触发）。既不能按名字导入、又没被声明为脚本的 `.py` 文件让构建直接报错，不会被悄悄漏掉
- **领域技能工具**: 内置浏览器领域技能的工具是普通模块，由 `builtin/__init__.py` 的静态注册表按名 `import`，随 harness 包的 `import` 扫描进包；目录名必须是标识符（`x_com`，不是 `x-com`）。清单 `manifest.json` 是 store 按路径读取的数据，`--collect-data` 带入，`domain_manifests` 列出它们，`bundle_verify.py` 要求它们在 `_internal/` 的相对路径上。
- **harness 数据文件**: 模型目录（`toolkits/llms/catalog/data/model_catalog.json`：上下文窗口、价格、能力）与分词表（`utils/_tiktoken_tables/`）由 harness 按 `__file__` 相对路径读取，靠 `--collect-data myrm_agent_harness` 进入 `_internal/`。缺了它们构建与启动照常，只是目录什么也答不出、token 计数转而访问网络，所以 `bundle_inventory.py` 的 `HARNESS_DATA_DIRS` 登记这两处，`harness_data_files` 列出其下的每个数据文件（目录被改名或为空即让构建报错，而不是什么也不核对），`bundle_verify.py` 要求它们都在 `_internal/myrm_agent_harness/` 的同一相对路径上
- **不随包的渠道 SDK**: `discord`、`davey`（Discord）与 `mautrix`、`aiohttp_socks`（Matrix）在 CI 的 sidecar 环境里是装着的，provider 全部进清单后 PyInstaller 会扫到它们的 `import` 并整包带入；它们由 `--exclude-module` 留在包外，登记在 `CHANNEL_SDKS_NOT_SHIPPED`（附对应渠道与理由）。实测带入它们使包多约 3.3 MiB、启动 CPU 多约 1 s；provider 代码照常随包。桌面端是否提供这两个渠道是待定的产品决策，决定提供时从登记里删掉对应项并重新测量启动
- **打包后核对**: PyInstaller 对解析不了的 hidden import 只给警告然后继续构建，所以光有清单不够。`build.py` 在产物生成后，用 server venv 的 Python（PyInstaller 的归档读取器在那里；CI 里 `python build.py` 自己跑在另一个解释器上）运行 `bundle_verify.py`：读出可执行文件里的 PYZ，要求清单里每个模块都在、`LAZY_THIRD_PARTY_PACKAGES` 里的第三方懒加载包都在、`CHANNEL_SDKS_NOT_SHIPPED` 里的包一个都不在、工具脚本与 harness 数据文件在 `_internal/` 的相对路径上、Monty 客户端模块在档且 worker 在 `_internal/monty_runtime/` 里可执行，任一不成立就点名并让构建失败。`test_desktop_sidecar_modules.py` 钉住清单与注册表和源码树的对应、按路径加载 Python 的代码都登记过、每个第三方懒加载包都是第一方源码真实的 import 且不被排除、构建命令带着 hook 目录与 SDK 排除、不随包 SDK 的 `import` 只出现在 Discord provider 的模块级，以及核对函数对缺模块、缺第三方懒加载包、混入 SDK、缺脚本、缺数据文件、缺 Monty worker（或它不可执行）、缺 Monty 客户端模块都会点名
- **macOS 解释器布局**: macOS 对一份新安装的每个原生文件在第一次被加载时扫描一次（XProtect，`XprotectService` 进程），所以安装或更新后的第一次启动要为后端加载的每个原生映像付一次扫描，实测约 0.14 s CPU/个。python.org 版 CPython 把标准库的扩展模块作为 59 个独立文件放在 `lib-dynload/`，后端启动即加载其中 48 个；uv 托管（python-build-standalone）的版本把它们链接进 `libpython`，只留 `_dbm` 一个在外。uv 在 PATH 上找得到 Python 时不会去下载自己的，而 runner 上 `actions/setup-python` 装的正是 python.org 版，所以 `.github/actions/build-sidecar` 的 `managed-python` 输入为 `'true'` 时在建 venv 前导出 `UV_PYTHON_PREFERENCE=only-managed`；只有 macOS 构建 job 传它（Windows 与 Linux 没有这种首次扫描，仍用 runner 的 Python）。`bundle_verify.py` 在 macOS 上读回 `_internal/**/lib-dynload/*.so`，多于 `MAX_STDLIB_EXTENSION_FILES`（5）就点名失败并给出修法，所以回退到 python.org 布局的构建发不出去；本机用系统 Python 构建 macOS sidecar 同样会被拦下，需设 `UV_PYTHON_PREFERENCE=only-managed`。`test_desktop_sidecar_python.py` 钉住只有 macOS job 传该输入、导出步骤带条件且先于 venv 同步，以及核对对两种布局与其他平台的判定。实测（一台 Apple M2 Max；v0.1.45 源码在本机用托管 Python 构建，对照已发布的 CI sidecar，5 组交替的全新拷贝首次启动）：就绪后加载的原生映像 104 → 56，`XprotectService` CPU 中位数 16.34 s → 9.54 s（−42%）。同一工作流产出的两份 CI macOS sidecar 的对照（基点提交的试运行对本改动的试运行；基线冻结的是 python.org 的 CPython 3.13.17，托管版是 3.13.18）：5 组交替首次启动，`XprotectService` CPU 中位数 18.79 s → 10.41 s（−45%），进程自身 CPU 不变（9.39 s 对 9.46 s）；10 组交替热启动，进程树退休的指令数相同（配对比值中位数 0.998），周期数没有上升（0.904）；标准库扩展文件 59 → 1
- **脚本沙箱 worker**: `browser_execute_script_tool` 的脚本在 Pydantic Monty 的 worker 子进程里执行。客户端（`pydantic_monty`）依次在显式路径、`MONTY_BIN`、Python 环境的 scripts 目录（`pydantic-monty-runtime` 轮子把它装成 `monty`，Windows 为 `monty.exe`）与 PATH 里找这个可执行文件；冻结后的应用一个也没有，不随包的后果是每个脚本都答「运行时不可用」，其余浏览器工具照常。客户端的编译核心在初始化时 `import pydantic_monty._binary`，PyInstaller 的 import 扫描看不到它。所以 `build.py` 用 `installed_monty_worker` 从构建所用解释器的 scripts 目录取 worker（找不到就在 PyInstaller 开始前失败，不去 PATH 上找：那会让产物依赖构建机），以 `--add-binary` 放进 `_internal/monty_runtime/`，并 `--collect-submodules pydantic_monty` 带上客户端的全部子模块；`monty_runtime_hook.py` 对 `MONTY_BIN` 是赋值而非默认：运行模型所写代码的沙箱必须是随包的这一份，不能是用户环境里恰好有的。冻结包里 worker 能否起来、在 macOS 公证下能否运行，要在真实构建上核对；整壳烟测不执行浏览器脚本，构建期的 `bundle_verify.py` 是唯一拦住缺 worker 的一环。`test_desktop_sidecar_monty_hook.py` 钉住钩子、构建命令与 worker 的定位
- **终端的伪控制台（Windows）**: 交互终端在 Windows 上跑在 pywinpty 上（harness 的 `terminal` 额外依赖，只有 Windows 会装）。它的伪控制台不是 Python：编译核心 `_winpty*.pyd`、控制台宿主 `OpenConsole.exe` 与 `conpty.dll`、`winpty.dll`、`winpty-agent.exe` 躺在模块旁边，运行时按路径加载，`import` 扫描看不到，`pyinstaller-hooks-contrib` 也没有它的钩子（2026.10 实查）；缺了它们构建、启动、`/health` 全部正常，只是每个终端一开就结束。所以 `winpty_options`（只在 Windows 上非空）以 `--hidden-import winpty --collect-binaries winpty --collect-data winpty` 带上：不用 `--collect-all`，因为它会把包自带的测试连同 pytest 一起拖进来；`.exe` 走数据、`.dll` 走二进制、`.pyd` 随导入。`bundle_verify.py` 在 Windows 上用 server venv 的 Python 取已安装的 pywinpty 目录（`winpty_native_files` 按后缀列出 `.pyd`、`.dll`、`.exe`，所以新版本改名或新增文件无需改清单），要求模块在档、每个文件在 `_internal/winpty/` 的同一相对路径上，否则构建失败；pywinpty 没装在构建环境里同样失败而不是跳过。`test_desktop_sidecar_winpty.py` 钉住选项只在 Windows 上出现且不含 `--collect-all`、构建命令带着它、核对函数对缺任一原生文件、缺模块、环境里没装都会点名、其他平台不受约束。**未在真实 Windows 构建上验证**：冻结后的 `conpty.dll` 能否被 `_winpty` 按路径找到、`OpenConsole.exe` 能否在 `--noconsole` 的 GUI 进程下起来，要在发布流水线的 Windows 构建与安装包上核对（核对函数只证明文件在包里）
- **架构**: PyInstaller 不能交叉编译，产物架构等于构建所用 Python 的架构；macOS 构建结束用 `lipo -archs` 与 `TARGET_ARCH` 对账，不一致直接失败（不会静默产出错架构的包）
- **布局契约**: 目录名与入口名在 `build.py`、`src-tauri/tauri.conf.json`（`bundle.resources`；Linux 为 `tauri.linux.conf.json` 的 `bundle.linux.appimage.files`）、`src-tauri/src/runtime/sidecar_path.rs` 必须一致，由 `myrm-agent-server/tests/architecture/test_desktop_sidecar_layout.py` 钉住；`bundle.resources` 的每一项都有产出方（sidecar 目录 ← `build.py`，`dist` 产物 ← 前端 artifact），由同目录 `test_desktop_release_inputs.py` 钉住
- **分词表**: token 计数用的 BPE 表（`cl100k_base`、`o200k_base`、`p50k_base`）是 harness 的随包数据（`myrm_agent_harness/utils/_tiktoken_tables/`，文件名即 tiktoken 缓存查找名），随 `--collect-data myrm_agent_harness` 进入 `_internal/`；`utils/tiktoken_tables.py` 在宿主未自带缓存目录时把 `TIKTOKEN_CACHE_DIR` 指向它，无外网的安装包同样能计数；因此没有单独的 tiktoken 缓存资源，Tauri 壳也不注入相关环境变量。前提（随包的三张表完好、`tiktoken_ext` 被收进包）由 `test_desktop_release_inputs.py` 以断网子进程钉住
- **标准流**: Windows 的 sidecar 以 `--noconsole` 构建，Tauri 壳是 GUI 进程，两者之间没有控制台句柄可继承，Python 启动时 `sys.stdin/stdout/stderr` 都是 `None`：往标准流画进度条或写诊断信息的库（tqdm，`huggingface_hub` 依赖它）抛 `AttributeError`，向标准流要描述符的调用（`faulthandler.enable()`）抛 `RuntimeError`（sidecar 入口以 `log_config=None` 启动 uvicorn，uvicorn 自己不读标准流）；stdout 被重定向到文件或管道时 Python 又按 ANSI 代码页（多为 cp1252）编码，启动日志里的第一个 emoji 就抛 `UnicodeEncodeError`。`stdio_runtime_hook.py` 在应用代码导入前用空设备补上缺失的流，并把输出流切到 UTF-8（无法编码的字符用替代符），因此任何启动方式、任何库输出和日志内容都不会让后端退出。第一个前提由 `test_desktop_sidecar_stdio.py` 复现并钉住（没有句柄时 Python 给出可写的标准流，对应用例即失败，钩子的这一半成为死代码，应删除）；编码一半由同一文件里的负向对照（强制 `PYTHONIOENCODING=cp1252`，不带钩子时启动横幅抛 `UnicodeEncodeError`）与钩子用例覆盖，代码页是强制的，所以不检测 Python 默认编码的变化：按 PEP 686，3.15 起默认 UTF-8，届时 `encoding=utf-8` 多余，`errors=replace` 仍防孤立代理字符让 stdout 抛错，需人工复核
- **环境变量**: `WEBUI_MODE`、`WEBUI_REMOTE_MODE`、`PORT`（Desktop 8080 / WebUI 25808）

## 运行模式

| 模式 | 绑定 | 用途 |
|------|------|------|
| Desktop Sidecar | `127.0.0.1:8080` | Tauri 内嵌后端 |
| WebUI Local | `127.0.0.1:25808` | 本机浏览器 |
| WebUI Remote | `0.0.0.0:25808` | 局域网/外网（需密码） |

## 依赖

- Python 3.13+、PyInstaller（`bundle_verify.py` 用它的归档读取器，所以跑在 server venv 的 Python 上）；macOS 发布构建的 Python 是 uv 托管的 3.13（见「macOS 解释器布局」）
- Harness：`ensure_production_harness_wheels()` 先按 `uv.lock` 同步 server 依赖（不含 harness），再把仓库内的 harness 构建成 wheel 装进 server venv；打包的是这份已安装的副本
- 父模块 [myrm-agent-desktop/_ARCH.md](../_ARCH.md)
