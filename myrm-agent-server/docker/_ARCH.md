# docker/ 模块架构

## 架构概述

Server 容器构建与运行时入口。两个 Dockerfile 都从本仓库源码构建：先用 `myrm-agent-harness/` 构建单个纯 Python wheel（与发往 PyPI 的产物同形），再以 `uv.lock` 安装其余全部依赖并装入该 wheel。`Dockerfile` 是面向自托管用户的镜像（root 启动 + `gosu` 降权，支持国内镜像构建参数）；`Dockerfile.official` 是云托管运行时镜像（`USER myrm` 非 root）。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `../Dockerfile` | 核心 | 自托管镜像：harness wheel 阶段 + `uv sync --frozen`（跳过 harness 本体）+ wheel 安装 + runtime verify | ✅ |
| `Dockerfile.official` | 核心 | 云托管运行时镜像：同上构建链，非 root 运行 | ✅ |
| `entrypoint.sh` | 核心 | 容器启动入口（Xvfb/VNC/D-Bus + export DISPLAY） | ✅ |
| `sandbox/` | 子模块 | Skill 沙箱镜像（与 server runtime 分离） | ✅ |

## 构建

云托管运行时镜像是 `Dockerfile.official` 的产物；Skill 沙箱镜像由 `sandbox/Dockerfile` 独立构建；`docker-compose.yaml` 不含 agent 镜像 profile。

**PID-1 治理（tini）**：三个 Dockerfile 均以 `/usr/bin/tini -g --` 作为容器 PID-1（`ENTRYPOINT`）：
- `Dockerfile` / `Dockerfile.official`：`tini -g -- /app/entrypoint.sh`，`-g` 让 tini 转发信号到整个进程组（配合 `entrypoint.sh` 内 Xvfb/VNC 等长驻子进程优雅退出）；`entrypoint.sh` 依 `$UID` 走 `gosu`（root 本地）或 `exec "$@"`（`USER myrm`）分支。
- `sandbox/Dockerfile`：`tini -g --` + `USER sandbox`，tini 以非 root 运行（同 uid 收割/转发，最小权限）。
- 云托管容器由 CP 契约以 `Entrypoint: ["/usr/bin/tini","-g","--","/bin/sh","-c"]` 覆盖镜像 ENTRYPOINT（root init shell → `runuser -u myrm` 降权）；`CapAdd` 含 `KILL`（runuser 降权后 tini 向 uid≠0 子进程转发信号所需）。

构建上下文为 **myrm-agent 仓库根**（含 `myrm-agent-harness/`、`myrm-agent-server/` 与 `shared/`，与 `docker-compose.yaml` backend build `context: ..` 一致）：

```bash
docker build -f myrm-agent-server/Dockerfile -t myrm-server .
docker build -f myrm-agent-server/docker/Dockerfile.official -t myrm/runtime:local .
```

上下文根的 `.dockerignore` 在传输前按名称排除任意层级的 `__pycache__`、`node_modules`、`.env` 与 `.env.*`（含已跟踪的 `.env.example`；Docker 不读 `.gitignore`，规则不看 git 是否跟踪），两个 Dockerfile 共用；前端镜像用自己的 `myrm-agent-frontend/Dockerfile.dockerignore`。

Runtime 阶段 `COPY shared /shared`，供 [providers.py](../app/services/agent/params/model_config/providers.py) 在 `/shared/config/provider_legacy_remap.json` 加载跨端 provider ID remap。

Runtime 阶段 `COPY myrm-agent-server/assets /app/assets`：服务端按自身根目录读取随包种子——预置技能 `prebuilt_skills/`、Agent 模板 `prebuilt_agents/`、推荐技能清单 `recommended_skills.yaml`。漏拷时镜像照常启动，却什么都种不出来：预置技能同步在 `SEEDS_DIR` 不存在时静默返回空结果，模板列表为空，Second Brain 预设报模板缺失，Discover 货架为空。守卫是 `tests/architecture/test_runtime_image_ships_assets.py`（两个 Dockerfile 的最后一个阶段都要把代码读取的资源目录从构建上下文拷进 `/app`），CI 的 `docker-image` 另在镜像内核对三类种子均非空。

依赖安装：`uv.lock` 把 harness 解析为本仓库 editable path source；镜像内用 `uv sync --frozen --all-extras --no-install-package myrm-agent-harness` 装其余依赖（harness 的依赖仍来自 lock），再 `uv pip install --no-deps` 装入 harness wheel，因此镜像里的 harness 不是 editable。Runtime 校验：`/app/.venv/bin/python -m myrm_agent_harness.runtime.install_guard.verify --matplotlib-cjk`。校验经解释器运行，不用 console script `verify-harness-distribution`：venv 在 builder 阶段按 `/build` 路径创建，其 console script 的 shebang 指向 `/build/.../python`，拷到 runtime 阶段的 `/app/.venv` 后该路径不存在，直接执行报 `not found`（退出码 127）。守卫是 `tests/architecture/test_runtime_image_runs_copied_venv_via_interpreter.py`（两个 Dockerfile 的最后一个阶段，构建期只经 `python -m` 运行拷入的 venv）。

Lock 约束：`tests/architecture/test_server_pyproject_lock_parity.py` 要求 harness 为 in-repo path source，且 `uv.lock` 只使用 `pypi.org` / `files.pythonhosted.org`（不含镜像站 URL）。

CI：`.github/workflows/server-architecture.yml`（push main 与每个 PR 都跑 `architecture` 与 `docker-image` 两个 job，不设路径过滤；`docker-image` 在仓库根 `docker build -f myrm-agent-server/Dockerfile`，容器内 smoke：import provider remap，并核对随包种子——预置技能、Agent 模板、推荐技能清单——均非空）；`install-smoke.yml`（`install.sh` 非 frozen 路径；Windows 仅 `workflow_dispatch`）。

升级 harness 依赖：改 `myrm-agent-harness/pyproject.toml` 后分别刷新 `myrm-agent-harness/uv.lock` 与 `myrm-agent-server/uv.lock`；harness 与 server 同仓同提交，无需先发 PyPI。
