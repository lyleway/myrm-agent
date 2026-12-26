"""
@input: 依赖 health_check 的「启动健康检查」，依赖 granian 外部库，依赖同目录 granian_log_config.json（granian 日志格式器配置）
@output: 对外提供 granian 多进程启动（仅适用于无嵌入式数据库的场景）；granian 自身日志经脱敏格式器写出
@pos: granian 服务器启动器 —— 多进程模式（可选）

🔄 更新规则：修改此文件后，请更新头注释 + 所属文件夹 _ARCH.md
"""

import os
import subprocess
import sys
from pathlib import Path

from app.startup.health_check import run_startup_health_check

# granian 的 `_granian` 与 `granian.access` 日志器带各自的 stdout 处理器且不向上传播，应用根处理器的脱敏管不到它们
# （含未处理异常的回溯）；granian 把这份文件合并进默认日志配置，把两个格式器换成脱敏格式器。
_LOG_CONFIG = Path(__file__).with_name("granian_log_config.json")


def start_with_granian(
    host: str,
    port: int,
    skip_port_check: bool = False,
    skip_health_check: bool = False,
    no_auto_recovery: bool = False,
) -> None:
    """使用 granian 启动（手动多进程模式，仅适用于无嵌入式数据库的场景）。"""
    # 运行健康检查
    run_startup_health_check(
        skip_health_check=skip_health_check,
        auto_recovery=not no_auto_recovery,
    )

    workers = int(os.getenv("GRANIAN_WORKERS", str(os.cpu_count() or 4)))

    print("🚀 Granian multi-process mode (SERVER_MODE=granian)")
    print("⚠️  Embedded SQLite/Qdrant may conflict with multi-process — use only with remote DB")
    if workers > 1:
        print("⚠️  Credential taint and share counts are kept per worker: a turn served by another worker cannot see them")
    print(f"📍 Starting server at http://{host}:{port}")
    print(f"💻 CPU cores: {os.cpu_count()}")
    print(f"👷 Workers: {workers}")

    # 设置环境变量供数据库工厂使用
    os.environ["GRANIAN_WORKERS"] = str(workers)
    os.environ["WEB_CONCURRENCY"] = str(workers)

    command = [
        "granian",
        "--interface",
        "asgi",
        "--host",
        host,
        "--port",
        str(port),
        "--workers",
        str(workers),
        "--runtime-mode",
        "mt",
        "--blocking-threads",
        "1",
        "--runtime-threads",
        "2",
        "--log-config",
        str(_LOG_CONFIG),
        "app.main:app",
    ]

    try:
        subprocess.run(command, check=True)
    except FileNotFoundError:
        print("❌ Error: 'granian' command not found.")
        print("💡 Install sandbox deps: uv sync --group sandbox")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n📍 Server stopped by user")
        sys.exit(0)
    except subprocess.CalledProcessError as e:
        print(f"❌ An error occurred while running granian: {e}")
        sys.exit(1)
