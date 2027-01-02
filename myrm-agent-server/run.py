#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""应用启动脚本

所有部署模式默认使用 uvicorn 单进程（沙箱内嵌入式 SQLite + Qdrant 需要单进程避免文件锁冲突）。
如需手动切换为 granian 多进程，设置 SERVER_MODE=granian（仅适用于无嵌入式数据库的场景）。

启动逻辑在 app/startup/ 子模块，本文件仅作为 CLI 入口。
"""

import argparse
import os
import socket

from app.core.infra.frontend_port import find_available_port
from app.startup.config_check import run_config_check
from app.startup.env_loader import init_environment
from app.startup.granian_runner import start_with_granian
from app.startup.server_lock import acquire_data_dir_lock, acquire_server_lock
from app.startup.uvicorn_runner import start_with_uvicorn

# 环境初始化（必须最先执行）
init_environment()

# 配置校验与迁移
run_config_check()

# 从环境变量读取默认端口和主机地址
_default_port = int(os.getenv("PORT", "8080"))
_default_host = os.getenv("HOST", "127.0.0.1")


def _should_use_granian() -> bool:
    """是否使用 granian 多进程模式。默认 uvicorn 单进程。"""
    return os.getenv("SERVER_MODE", "").lower() == "granian"


def _fail_startup(message: str, *, permanent: bool) -> None:
    print(f"❌ {message}", flush=True)
    if permanent:
        from app.services.system_service.exit_codes import permanent_exit_code

        raise SystemExit(permanent_exit_code())
    raise SystemExit(1)


def _port_bindable(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="启动应用服务器")
    parser.add_argument(
        "--skip-port-check",
        action="store_true",
        help="跳过端口占用检查",
    )
    parser.add_argument(
        "-p",
        "--port",
        type=int,
        default=None,
        help=f"指定端口号（默认从 PORT 环境变量读取，无则为 {_default_port}）",
    )
    parser.add_argument(
        "-H",
        "--host",
        type=str,
        default=None,
        help=f"指定主机地址（默认从 HOST 环境变量读取，无则为 {_default_host}）",
    )
    parser.add_argument(
        "--webui",
        action="store_true",
        help="启动 WebUI 模式（浏览器访问模式）",
    )
    parser.add_argument(
        "--remote",
        action="store_true",
        help="允许远程访问（仅 WebUI 模式有效，绑定到 0.0.0.0）",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="不自动打开浏览器（仅 WebUI 模式有效）",
    )
    parser.add_argument(
        "--no-qrcode",
        action="store_true",
        help="不显示二维码（仅 WebUI 模式有效）",
    )
    parser.add_argument(
        "--skip-health-check",
        action="store_true",
        help="跳过启动前的资源健康检查",
    )
    parser.add_argument(
        "--no-auto-recovery",
        action="store_true",
        help="禁用自动恢复（健康检查失败时不尝试修复）",
    )
    parser.add_argument(
        "--service",
        action="store_true",
        help="以受管无头用户服务运行（固定回环端口、不输出临时凭据、不自动切换端口）",
    )
    args = parser.parse_args()

    service_mode = args.service or os.getenv("MYRM_SERVICE_MODE") == "1"
    if args.service:
        os.environ["MYRM_SERVICE_MODE"] = "1"

    # 处理 WebUI 模式参数
    if args.webui:
        if service_mode:
            if args.port is not None:
                preferred_port = args.port
            else:
                raw_service_port = os.getenv("MYRM_SERVICE_PORT", "").strip()
                try:
                    preferred_port = int(raw_service_port) if raw_service_port else 25808
                except ValueError:
                    _fail_startup(f"Invalid MYRM_SERVICE_PORT: {raw_service_port!r}", permanent=True)
        else:
            preferred_port = args.port if args.port is not None else 25808
        if service_mode:
            if args.remote:
                _fail_startup(
                    "Managed service keeps loopback-only access; remote binding requires explicit auth and transport validation",
                    permanent=True,
                )
            if args.skip_port_check:
                _fail_startup("Managed service does not allow --skip-port-check", permanent=True)
            if args.host is not None and args.host not in {"127.0.0.1", "localhost"}:
                _fail_startup("Managed service must bind 127.0.0.1", permanent=True)
            host = "127.0.0.1"
        elif args.remote:
            host = "0.0.0.0"
        else:
            host = args.host or "127.0.0.1"
        os.environ.setdefault("DEPLOY_MODE", "local")
        os.environ["WEBUI_MODE"] = "true"
        os.environ["WEBUI_REMOTE_MODE"] = "true" if args.remote and not service_mode else "false"
    else:
        if service_mode:
            _fail_startup("Managed service requires --webui", permanent=True)
        preferred_port = args.port if args.port is not None else _default_port
        host = args.host if args.host is not None else _default_host
        os.environ.setdefault("DEPLOY_MODE", "local")

    service_exit_code = 1
    if service_mode:
        from app.server.spa_static import resolve_frontend_dist_dir
        from app.services.system_service.exit_codes import permanent_exit_code

        service_exit_code = permanent_exit_code()
        if resolve_frontend_dist_dir() is None:
            _fail_startup(
                "Frontend build not found; run bun run build in myrm-agent-frontend before installing the service",
                permanent=True,
            )

    # 获取 OS 级文件锁，避免多开冲突
    if not args.skip_port_check:
        acquire_server_lock(preferred_port, failure_exit_code=service_exit_code)
    # 端口锁不覆盖数据目录：不同端口仍会争用 data.db/qdrant，必须再加一道闸。
    acquire_data_dir_lock(failure_exit_code=service_exit_code)

    if service_mode:
        # 固定端口：绝不自动漂移，端口被占或无法绑定都按永久配置错误退出，避免服务管理器反复重试。
        port = preferred_port
        if not _port_bindable(host, port):
            _fail_startup(
                f"Managed service port {host}:{port} is already in use; free it or reinstall with a different --port and data directory",
                permanent=True,
            )
    elif not args.skip_port_check:
        # 自动探测可用端口（避免端口冲突）
        port = find_available_port(preferred_port, host)
        if port != preferred_port:
            print(f"\n⚠️  端口 {preferred_port} 已被占用，已自动切换到 {port}")
            print(f"💡 后端实际端口: http://{host}:{port}")
            print(f"📌 如需固定端口，请先释放 {preferred_port} 端口上的占用进程，或通过 -p 指定其它可用端口\n")
        else:
            port = preferred_port
    else:
        port = preferred_port

    print(f"🔧 配置: host={host}, port={port}")

    from app.server.runtime_dev_info import set_runtime_listen

    set_runtime_listen(
        port=port,
        host=host,
        dev_mode="standalone_webui" if args.webui else "split_dev",
    )

    if args.webui:
        print("💡 WebUI mode — or use: myrm start")
    else:
        print(f"💡 Backend :{port} — UI: myrm start  or  bun run dev → http://localhost:3000")

    if _should_use_granian():
        if service_mode:
            _fail_startup("Managed service supports the single-process uvicorn runner only", permanent=True)
        start_with_granian(
            host=host,
            port=port,
            skip_port_check=args.skip_port_check,
            skip_health_check=args.skip_health_check,
            no_auto_recovery=args.no_auto_recovery,
        )
    else:
        start_with_uvicorn(
            host=host,
            port=port,
            skip_port_check=args.skip_port_check,
            webui_mode=args.webui,
            remote_mode=args.remote,
            no_browser=args.no_browser,
            no_qrcode=args.no_qrcode,
            skip_health_check=args.skip_health_check,
            no_auto_recovery=args.no_auto_recovery,
            service_mode=service_mode,
        )
