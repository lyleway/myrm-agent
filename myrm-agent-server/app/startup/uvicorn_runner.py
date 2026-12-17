"""
@input: 依赖 gc_policy 的「启动期暂停循环 GC」、health_check 的「启动健康检查」、config.env 的调试开关、config.deploy_mode 的运行方式判断、core.infra.frontend_launcher 的 WebUI 前端启动（FrontendLauncher）、core.infra.frontend_port 的前端端口登记、services.webui 的二维码、一次性设置令牌与令牌链接的落点（entry_link）、app.main 的 ASGI 应用、harness 的本机局域网地址（get_local_ip），依赖 uvicorn 外部库
@output: 对外提供 uvicorn 单进程启动（含 WebUI 模式、QR 码、浏览器自动打开；远程模式的二维码与入口链接指向前端的局域网地址）；uvicorn 自身日志并入应用的根日志处理器（脱敏由 configure_logging 装的根处理器负责，级别由本启动器传的 log_level 决定）
@pos: uvicorn 服务器启动器 —— 默认启动模式

🔄 更新规则：修改此文件后，请更新头注释 + 所属文件夹 _ARCH.md
"""

from __future__ import annotations

import os
import signal
import sys
import webbrowser
from typing import TYPE_CHECKING

from app.config.env import is_debug_mode
from app.startup.gc_policy import defer_collection
from app.startup.health_check import run_startup_health_check

if TYPE_CHECKING:
    from app.core.infra.frontend_launcher import FrontendLauncher


def _uvloop_available() -> bool:
    """Check if uvloop is installed (provides ~2-3x IO performance)."""
    try:
        import uvloop  # noqa: F401

        return True
    except ImportError:
        return False


def _display_qrcode_terminal(url: str) -> None:
    """在终端显示二维码。"""
    try:
        from app.services.webui.qrcode import generate_qrcode_ascii

        print("\n📱 Scan QR Code to access on mobile:\n")
        qr_ascii = generate_qrcode_ascii(url, border=1)
        print(qr_ascii)
        print(f"\nOr visit: {url}\n")
    except ImportError:
        print("\n⚠️  QR code display requires 'qrcode' package")
        print(f"Visit: {url}\n")
    except Exception as e:
        print(f"\n⚠️  Failed to generate QR code: {e}")
        print(f"Visit: {url}\n")


def start_with_uvicorn(
    host: str,
    port: int,
    skip_port_check: bool = False,
    webui_mode: bool = False,
    remote_mode: bool = False,
    no_browser: bool = False,
    no_qrcode: bool = False,
    skip_health_check: bool = False,
    no_auto_recovery: bool = False,
) -> None:
    """使用 uvicorn 启动（本地单进程模式）。

    Args:
        host: 绑定主机地址
        port: 绑定端口号
        skip_port_check: 是否跳过端口检查
        webui_mode: 是否为 WebUI 模式
        remote_mode: 是否允许远程访问
        no_browser: 是否禁止自动打开浏览器
        no_qrcode: 是否禁止显示二维码
        skip_health_check: 是否跳过健康检查
        no_auto_recovery: 是否禁用自动恢复
    """
    # 先于 `from app.main import app`：导入阶段的循环 GC 暂停由 lifespan 就绪后的 settle_collection_after 恢复。
    defer_collection()

    # 运行健康检查
    run_startup_health_check(
        skip_health_check=skip_health_check,
        auto_recovery=not no_auto_recovery,
    )

    frontend_launcher_instance: FrontendLauncher | None = None

    if webui_mode:
        frontend_launcher_instance = _setup_webui_mode(
            host,
            port,
            remote_mode,
            no_qrcode,
            no_browser,
        )
    else:
        _print_local_mode_info(host, port)

    force_exit_count = 0

    def _cleanup_frontend() -> None:
        if frontend_launcher_instance:
            frontend_launcher_instance.stop()

    def force_exit_handler(signum: int, frame: object) -> None:
        nonlocal force_exit_count
        force_exit_count += 1
        if force_exit_count >= 2:
            _cleanup_frontend()
            print("\n🛑 强制退出...")
            os._exit(1)
        else:
            print("\n⏳ 正在优雅关闭...再按一次 Ctrl+C 强制退出")
            signal.signal(signal.SIGINT, force_exit_handler)
            raise KeyboardInterrupt()

    try:
        import uvicorn

        from app.main import app

        if frontend_launcher_instance:
            app.state.frontend_launcher = frontend_launcher_instance

        signal.signal(signal.SIGINT, force_exit_handler)

        loop_impl = "uvloop" if _uvloop_available() else "auto"
        uvicorn_log_level = "debug" if is_debug_mode() else "warning"
        uvicorn.run(
            app,
            host=host,
            port=port,
            log_level=uvicorn_log_level,
            access_log=is_debug_mode(),
            loop=loop_impl,
            timeout_graceful_shutdown=120,
            # uvicorn 默认的 dictConfig 给自己的日志器装私有处理器并关闭传播，未处理异常的回溯与带查询串的请求行
            # 因此绕过根处理器的脱敏；None 让这些日志器沿用 configure_logging() 装的根处理器，级别由上面的 log_level 定。
            log_config=None,
        )
        # uvicorn 正常返回 = 已停止接新请求且完成 drain。此处必须 os._exit：
        # 解释器 finalize 阶段会 join 残留的非 daemon 线程（连接池/线程池 worker），
        # 一旦卡住进程就以「已释放端口但永不退出」的形式悬挂，继续占着数据目录锁，
        # 让下一次启动被拒绝（用户看到的是「数据目录已被另一个实例占用」）。
        _exit_after_server_stop(frontend_launcher_instance)
    except KeyboardInterrupt:
        _cleanup_frontend()
        print("\n📍 Server stopped by user")
        _hard_exit(0)
    except ImportError as e:
        _cleanup_frontend()
        print(f"❌ Import Error: {e}")
        import traceback

        traceback.print_exc()
        _hard_exit(1)
    except Exception as e:
        _cleanup_frontend()
        print(f"❌ Error starting uvicorn: {e}")
        import traceback

        traceback.print_exc()
        _hard_exit(1)


def _hard_exit(code: int) -> None:
    """Flush stdio then leave without running interpreter finalization."""
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(code)


def _exit_after_server_stop(frontend_launcher_instance: FrontendLauncher | None) -> None:
    if frontend_launcher_instance is not None:
        try:
            frontend_launcher_instance.stop()
        except Exception as exc:  # pragma: no cover - best-effort teardown
            print(f"⚠️  Frontend stop during shutdown failed: {exc}")
    print("📍 Server stopped")
    _hard_exit(0)


def _lan_frontend_url(local_ip: str, launcher: FrontendLauncher | None) -> str:
    """手机在同一 Wi-Fi 下打开前端的地址；前端没起来或本机没有局域网地址时为空串，绝不拼出 ``http://:端口``。"""
    if launcher is None or not local_ip:
        return ""
    return f"http://{local_ip}:{launcher.port}"


def _remote_entry_url(network_url: str, entry_path: str) -> str:
    """远程模式下手机要打开的入口：有一次性令牌的落点时是入口链接，否则是裸地址；没有可达地址时为空串。

    落点（设置页或登录页）是前端页面，所以 ``network_url`` 必须是前端的地址；后端端口上没有这些页面。
    """
    if not network_url:
        return ""
    return f"{network_url}{entry_path}"


def _setup_webui_mode(
    host: str,
    port: int,
    remote_mode: bool,
    no_qrcode: bool,
    no_browser: bool,
) -> FrontendLauncher | None:
    """配置 WebUI 模式：启动前端、显示连接信息、QR 码、打开浏览器。返回 frontend_launcher 或 None。"""
    bind_host = "0.0.0.0" if remote_mode else "127.0.0.1"

    print("=" * 70)
    print("🚀 MyrmAgent - WebUI Mode")
    print("=" * 70)
    print(f"📍 Backend: http://127.0.0.1:{port}")

    # Launch Next.js standalone frontend
    from app.core.infra.frontend_launcher import launch_frontend
    from app.core.infra.frontend_port import register_frontend_launcher

    frontend_launcher_instance = launch_frontend(
        api_port=port,
        api_host="127.0.0.1",
        frontend_port=3000,
        bind_host=bind_host,
    )

    if frontend_launcher_instance:
        # 配对链接要指向前端实际绑定的端口：默认端口被占用时会换端口，重启也可能再换。
        register_frontend_launcher(frontend_launcher_instance)
        frontend_url = frontend_launcher_instance.url
        print(f"📍 Frontend: {frontend_url}")
    else:
        frontend_url = f"http://127.0.0.1:{port}/api/v1/webui/welcome"
        print("⚠️  Frontend unavailable, falling back to API-only mode")

    # Remote mode: generate the one-time token and the frontend page its link lands on
    entry_path = ""
    entry_url = ""
    if remote_mode:
        from myrm_agent_harness.utils import get_local_ip

        network_url = _lan_frontend_url(get_local_ip(), frontend_launcher_instance)
        try:
            from app.services.webui.entry_link import entry_path as token_entry_path
            from app.services.webui.temp_token import temp_token_service

            entry_path = token_entry_path(temp_token_service.generate_token())
        except Exception as e:
            print(f"⚠️  Warning: Failed to generate setup token: {e}")
        entry_url = _remote_entry_url(network_url, entry_path)

        if network_url:
            print(f"🌐 Network: {network_url}")
        elif frontend_launcher_instance is None:
            print("⚠️  Other devices cannot reach this server: no frontend is running")
        else:
            print("⚠️  No private network address found on this machine, so no ready-made link can be shown")
        print("=" * 70)
        print("🔐 Remote Mode - Authentication Required")
        print("=" * 70)
        if entry_path and entry_url:
            print(f"🔑 Entry URL (valid for 15 minutes): {entry_url}")
        elif entry_url:
            print(f"🔑 Access: {entry_url}")
        elif entry_path and frontend_launcher_instance is not None:
            # The token is the only way into the first setup and what lets another device in afterwards, so its path is
            # shown even when there is no address to build a link on (a host with a public address on its network card,
            # a container, an offline machine).
            print(f"🔑 Entry path (valid for 15 minutes): {entry_path}")
            print(f"   Open it on this machine's own address, frontend port {frontend_launcher_instance.port}")
        print()
        print("⚠️  Security Notice:")
        print("   This server uses HTTP. For remote access over untrusted networks,")
        print("   use a reverse proxy (nginx/Caddy) with HTTPS to encrypt traffic.")
        print("   The proxy must pass through the public Host header or the client address")
        print("   (X-Forwarded-For); otherwise its requests count as local and skip login.")
        print("   A proxy on another machine counts as remote whoever its visitor is, unless its")
        print("   address is listed in FORWARDED_ALLOW_IPS; then the visitor's own address decides.")
    else:
        print("📍 Local Mode - No authentication required")

    print("=" * 70)
    print("💾 Database: Shared with Desktop mode")
    print("✅ Configurations are synchronized")
    print("=" * 70)

    # QR code display
    if not no_qrcode:
        if not remote_mode:
            _display_qrcode_terminal(frontend_url)
        elif entry_url:
            _display_qrcode_terminal(entry_url)

    print()

    # Open browser (pointing to frontend, not backend)
    if not no_browser:
        if remote_mode and entry_path:
            webbrowser.open(f"{frontend_url}{entry_path}")
        elif remote_mode:
            webbrowser.open(f"{frontend_url}/auth/login")
        else:
            webbrowser.open(frontend_url)

    return frontend_launcher_instance


def _print_local_mode_info(host: str, port: int) -> None:
    """打印本地模式启动信息。"""
    from app.config.deploy_mode import is_webui_mode

    mode_label = "WebUI" if is_webui_mode() else "Local"
    loop_label = "uvloop" if _uvloop_available() else "asyncio"
    print(f"🐍 {mode_label} Mode: uvicorn (single-process, {loop_label})")
    print(f"📍 Starting server at http://{host}:{port}")
