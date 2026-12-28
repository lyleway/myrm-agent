# backends/linux/

## Overview
Linux X11 desktop backend: scrot / gnome-screenshot + xdotool, shell-free command runner, hybrid ASCII-typing / clipboard-paste text input, read-only environment probes.

Linux-only. Loaded by `session.py` when `detect_platform().os_type == "linux"`.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Linux 后端包入口（无再导出，调用方按子模块导入）。 | — |
| backend.py | Core | Linux backend — scrot/gnome-screenshot + xdotool + DISPLAY auto-detection；`_run_cmd` 不经 shell（`create_subprocess_exec`，命令串只 `shlex.split` 一次），显示器编号经 `env` 传入，缺工具回 127，超时杀进程回 124，调用被取消时杀掉子进程；输入命令经 `_run_input` 校验退出码（缺工具即失败；xdotool 对未知键名退出 0 但 stderr 报 `No such key name`，同样判失败）；长驻命令经 `_start_cmd` 启动（同样不经 shell，stdin 写入后关闭、stderr 管道留给调用方读取，缺工具抛 RuntimeError，由调用方负责停止）；`type_text` 交给 `text_io.py` 的 `X11TextInput`；`screen_context` / 分辨率 / 环境就绪度交给 `probes.py`；`key` 把规范组合经 `keys.exit_names` 取 X11 键名、用 `+` 连成一个 xdotool 参数（xdotool 同一参数内的键同时按下、多个参数则逐个按，所以整组只能是一个参数），经 `shlex.quote` 引用；指针动作按住的修饰键名取自 `keys.vocabulary.MODIFIER_EXITS`. | ✅ |
| text_io.py | Core | Linux X11 文本输入 — `X11TextInput.enter`：纯 ASCII 经 stdin 交给 `xdotool type --delay N --file -`（分块，不进命令行参数，不碰剪贴板）；含任何非 ASCII 字符的文本整段走 xclip + Ctrl+V 粘贴（xdotool 逐字符重映射键码，真实应用会丢字、串字），粘贴前读原剪贴板（3 秒超时防所有者卡死），由前台 `xclip -quiet` 持有剪贴板并经其 stderr 数「已应答的内容读取」（`Waiting for selection request number N`；TARGETS 探测不计数），Ctrl+V 之后至少停 0.1 秒、再等到应用真正读走文本才写回原内容——应用处理 Ctrl+V 的时刻取决于机器负载，固定停顿在高负载下会让应用读到被写回的旧剪贴板（等待上限 2 秒，防止忽略 Ctrl+V 的窗口拖住每次粘贴并记 WARNING；所有者被剪贴板管理器取代后读取不可见，只剩固定停顿），`finally` 写回原内容（原为空也写回空串，凭据不残留）：写回用的 xclip 在父进程退出时就返回，而它 fork 出的子进程要等被调度才真正占住剪贴板，高负载下这一刻可能晚到下一次粘贴中途把剪贴板抢走，所以写回后要等粘贴所有者因被取代而退出（上限 2 秒，超时记 WARNING；所有者早已被剪贴板管理器取代时无从确认）才算写回完成，再停掉 xclip（写回失败或被取消时也停，粘贴的文本不再被提供），实例级锁串行重叠粘贴；xclip 起不来或迟迟不报告持有时报错并附其 stderr；ASCII 分块失败报「typed N of M characters」；命令运行器与长驻命令启动器由后端注入. | ✅ |
| probes.py | Core | Linux 屏幕与环境只读探测 — `probe_linux_capturable`（scrot / gnome-screenshot 实截一张并判定可用）、`detect_linux_resolution`（xdpyinfo / xrandr，读不到回退 1920x1080 并记 WARNING）、`read_screen_context`（xdotool 读活动窗口标题与鼠标位置，读不到回退空串 / (0, 0)）、`linux_permission_status`（xdotool、截图工具、DISPLAY / Wayland 是否齐备）；仅被 `backend.py` 引用. | ✅ |
