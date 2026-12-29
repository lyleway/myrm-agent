# MyrmAgent Desktop

> MIT · Tauri 桌面客户端，内嵌 Python 后端 Sidecar + Rust 进程内静态服务托管的 Vite SPA。

模块架构见 **[_ARCH.md](_ARCH.md)** · Rust 模块 **[src-tauri/src/_ARCH.md](src-tauri/src/_ARCH.md)**。

## 安装

从 [GitHub Releases](https://github.com/lyleway/myrm-agent/releases/latest) 或 [myrmagent.ai/download](https://myrmagent.ai/download) 下载安装包。

## 发布（CI）

推送语义化 tag 触发 `.github/workflows/desktop-release.yml`：

```bash
git tag v0.1.0
git push origin v0.1.0
```

工作流构建 macOS（Apple Silicon 优先发布）/ Windows / Linux 安装包；`finalize-release` 生成 `latest.json` 与各资产 `.sha256`，并发布**非 draft** GitHub Release（`releases/latest` API 与官网 `bake:release` 可拾取）。版本号从 git tag 注入 `tauri.conf.json`。签名密钥见 [DESKTOP_RELEASE_SYSTEM.md](DESKTOP_RELEASE_SYSTEM.md)。

## 本地构建

路径相对于 **myrm-agent 仓库根**：

```bash
cd myrm-agent-desktop

# 1. Sidecar 二进制（Python 后端）
python sidecar/build.py

# 2. 构建 Vite 静态前端（Tauri bundle 资源 `frontend` → `dist/`）
bash scripts/build-frontend.sh

# 3. Tauri 开发（自动拉起 Vite dev server；release 由 Rust 静态服务托管 dist）
cd src-tauri && cargo tauri dev
```

无随包 Node.js 运行时；静态前端由 Rust `axum` 在 `127.0.0.1:13000` 提供。

开发构建（`cargo tauri dev`）的数据目录默认是 `~/.myrm-desktop-dev`，不会打开真实的 `~/.myrm`，也不会注册系统登录项；`MYRM_DESKTOP_DATA_DIR` 显式指定时以它为准，此时设置里的目录迁移不可用。

Sidecar 对照见 [_ARCH.md](_ARCH.md) § Sidecar 对照表。

## 许可证

MIT
