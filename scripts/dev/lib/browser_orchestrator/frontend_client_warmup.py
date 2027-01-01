#!/usr/bin/env python3
"""CDP client hydration warmup — warm the Vite client module graph before MCP E2E."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Protocol

# 作为脚本直接执行时（`python .../browser_orchestrator/frontend_client_warmup.py`），sys.path[0] 指向模块自身所在
# 目录而非 dev lib 根，导致模块级导入 e2e_core.* / dev_gate.* 失败；
# 自举 dev lib 根（当前目录的父目录或向上两级），与 dev_gate/cli.py 保持同模式。
if __package__ in (None, ""):
    _lib_root = str(Path(__file__).resolve().parent.parent)
    if _lib_root not in sys.path:
        sys.path.insert(0, _lib_root)

from e2e_core.dev_ports import shared_ui_base
from e2e_core.infra_browser_registry import register_infra_target, unregister_infra_target

try:
    from cdp_chat.support import (
        E2E_BRIDGE_INSTALL_JS,
        PAGE_PROBE_JS,
        e2e_api_base_inject_js,
    )
except ImportError:
    E2E_BRIDGE_INSTALL_JS = ""
    PAGE_PROBE_JS = ""
    e2e_api_base_inject_js = None  # type: ignore[assignment]

_HYDRATED_EXPRESSION = (
    PAGE_PROBE_JS
    or """
(() => {
  const input = document.querySelector('[data-chat-input]');
  const skeleton = !!document.querySelector('[aria-label="Loading messages"]');
  if (skeleton || !input) return false;
  const fiberKey = Object.keys(input).find((k) => k.startsWith('__reactFiber$'));
  return !!fiberKey || !!(window.__MYRM_E2E_CHAT__?.setInputMessage);
})()
""".strip()
)


def _probe_hydrated(probe_value: object) -> bool:
    if not isinstance(probe_value, dict):
        return probe_value is True
    if probe_value.get("wikiHandlersReady") is True:
        return True
    if probe_value.get("skeleton"):
        return False
    if probe_value.get("hasInput") and probe_value.get("clientHydrated"):
        return True
    if probe_value.get("hasLayout") and probe_value.get("clientHydrated"):
        return True
    # Under parallel CPU load React fiber keys can lag while bridge/input/layout
    # are already live (phase-c preseal 20260813T011031Z: hasBridge+hasInput+hasLayout
    # but clientHydrated=false for 4×30s). WarmShell logical heat only needs a
    # usable chat shell, not fiber introspection stability.
    if (
        probe_value.get("hasBridge")
        and probe_value.get("hasInput")
        and probe_value.get("hasLayout")
        and not probe_value.get("skeleton")
    ):
        return True
    return False


_RESET_CHAT_EXPRESSION = """
(() => {
  if (document.querySelector('[data-chat-input]')) {
    return { ok: true, mode: 'already' };
  }
  const newBtn = Array.from(document.querySelectorAll('aside button')).find((b) => {
    const text = (b.textContent || '').trim();
    return text.includes('新对话') || text.includes('New chat');
  });
  if (newBtn) {
    newBtn.click();
    return { ok: true, mode: 'new-chat' };
  }
  return { ok: false, mode: 'no-button' };
})()
""".strip()


class CdpSocket(Protocol):
    async def send(self, message: str) -> None: ...

    async def recv(self) -> str | bytes: ...


def _fetch_json(url: str, *, timeout: float = 10.0, method: str = "GET") -> object:
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _target_from_list(cdp_port: int, target_id: str) -> dict[str, object]:
    targets = _fetch_json(f"http://127.0.0.1:{cdp_port}/json/list", timeout=10.0)
    if not isinstance(targets, list):
        raise RuntimeError("CDP /json/list returned unexpected payload")
    for entry in targets:
        if isinstance(entry, dict) and entry.get("id") == target_id:
            ws_url = entry.get("webSocketDebuggerUrl")
            if isinstance(ws_url, str) and ws_url.startswith("ws://"):
                return entry
    raise RuntimeError(f"CDP target {target_id} missing from /json/list")


async def _target_from_list_retry(
    cdp_port: int, target_id: str, *, attempts: int = 25, delay_sec: float = 0.3
) -> dict[str, object]:
    last_error = "unknown"
    for attempt in range(1, attempts + 1):
        try:
            return _target_from_list(cdp_port, target_id)
        except RuntimeError as exc:
            last_error = str(exc)
            if attempt < attempts:
                await asyncio.sleep(delay_sec)
    raise RuntimeError(last_error)


async def _create_background_target(
    cdp_port: int, *, initial_url: str = "about:blank"
) -> dict[str, object]:
    try:
        import websockets
    except ImportError as exc:
        raise RuntimeError(
            "websockets package required — run: cd myrm-agent-server && uv sync"
        ) from exc

    version = _fetch_json(f"http://127.0.0.1:{cdp_port}/json/version", timeout=10.0)
    if not isinstance(version, dict):
        raise RuntimeError("CDP /json/version returned unexpected payload")
    browser_ws = version.get("webSocketDebuggerUrl")
    if not isinstance(browser_ws, str) or not browser_ws.startswith("ws://"):
        raise RuntimeError("CDP browser missing webSocketDebuggerUrl")

    msg_id = 1
    target_id: str | None = None
    deadline = time.monotonic() + 15.0

    try:
        async with websockets.connect(
            browser_ws, open_timeout=15, max_size=8 * 1024 * 1024
        ) as ws:
            await ws.send(
                json.dumps(
                    {
                        "id": msg_id,
                        "method": "Target.createTarget",
                        "params": {"url": initial_url, "background": True},
                    }
                )
            )
            while time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                raw = await asyncio.wait_for(ws.recv(), timeout=min(5.0, remaining))
                response = json.loads(raw)
                if not isinstance(response, dict):
                    continue
                if response.get("id") != msg_id:
                    continue
                if "error" in response:
                    err = response["error"]
                    detail = err.get("message", err) if isinstance(err, dict) else err
                    raise RuntimeError(f"Target.createTarget failed: {detail}")
                result = response.get("result")
                if not isinstance(result, dict):
                    raise RuntimeError("Target.createTarget missing result")
                candidate = result.get("targetId")
                if isinstance(candidate, str) and candidate:
                    target_id = candidate
                    break
            if target_id is not None:
                # background:true tabs pause requestAnimationFrame, which stalls
                # Suspense/lazy route hydration can keep content in hidden
                # placeholders and the UI stays blank (§19.11 TAB-6b). Follow the
                # §26.26 OFFSCREEN-NORMAL SSOT: park the tab's window offscreen
                # (windowState=normal + far offscreen) so visibilityState stays
                # visible and rAF keeps running until this temporary warmup tab
                # is closed. Chrome clamps macOS window positions to
                # `-(width-40)`, so a negative `left` means the window is pushed
                # off the visible desktop — do not expect -20000.
                #
                # NEVER fall back to `Target.activateTarget`: E2E Chrome shares
                # the same .app bundle as the user's own Chrome, so any
                # activation raises the whole app and steals macOS focus.
                # If the park failed, keep rendering
                # via `Emulation.setFocusEmulationEnabled` — it reports focus +
                # visibility to the page without touching window ordering.
                parked = False
                try:
                    win_info = await _cdp_request(
                        ws,
                        msg_id + 1,
                        "Browser.getWindowForTarget",
                        {"targetId": target_id},
                        deadline=time.monotonic() + 10.0,
                    )
                    result = win_info.get("result")
                    window_id = (
                        result.get("windowId") if isinstance(result, dict) else None
                    )
                    if isinstance(window_id, int) and window_id > 0:
                        await _cdp_request(
                            ws,
                            msg_id + 2,
                            "Browser.setWindowBounds",
                            {
                                "windowId": window_id,
                                "bounds": {
                                    "windowState": "normal",
                                    "left": -24000,
                                    "top": -24000,
                                    "width": 1400,
                                    "height": 900,
                                },
                            },
                            deadline=time.monotonic() + 10.0,
                        )
                        # setWindowBounds can return success while Chrome ignores
                        # the move on shared windows (surface/daemon also manage
                        # it). Re-read to confirm the park actually took effect:
                        # Chrome clamps `left` to `-(width-40)` ≈ -1360, so any
                        # negative `left` means the window is off the visible
                        # desktop (§26.26 focus-theft fix).
                        win_check = await _cdp_request(
                            ws,
                            msg_id + 3,
                            "Browser.getWindowForTarget",
                            {"targetId": target_id},
                            deadline=time.monotonic() + 10.0,
                        )
                        check_result = win_check.get("result")
                        check_bounds = (
                            check_result.get("bounds")
                            if isinstance(check_result, dict)
                            else None
                        )
                        if isinstance(check_bounds, dict):
                            left = check_bounds.get("left")
                            parked = isinstance(left, (int, float)) and left < 0
                except (OSError, TimeoutError, RuntimeError, json.JSONDecodeError):
                    parked = False
                if not parked:
                    # Rendering fallback that never activates the window:
                    # Emulation.setFocusEmulationEnabled keeps rAF + visibility
                    # reported to the page (§26.26), without makeKeyAndOrderFront.
                    try:
                        await ws.send(
                            json.dumps(
                                {
                                    "id": msg_id + 4,
                                    "method": "Emulation.setFocusEmulationEnabled",
                                    "params": {"enabled": True},
                                }
                            )
                        )
                        await asyncio.wait_for(ws.recv(), timeout=5.0)
                    except (OSError, asyncio.TimeoutError, json.JSONDecodeError):
                        pass
    except Exception:
        if target_id is not None:
            await _close_target(cdp_port, target_id)
        raise

    if target_id is None:
        raise RuntimeError("Target.createTarget timed out waiting for targetId")

    try:
        return await _target_from_list_retry(cdp_port, target_id)
    except RuntimeError:
        await _close_target(cdp_port, target_id)
        raise


async def _cdp_request(
    ws: CdpSocket,
    msg_id: int,
    method: str,
    params: dict[str, object] | None = None,
    *,
    deadline: float,
) -> dict[str, object]:
    payload: dict[str, object] = {"id": msg_id, "method": method}
    if params is not None:
        payload["params"] = params
    await ws.send(json.dumps(payload))

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"CDP request timed out: {method}")
        raw = await asyncio.wait_for(ws.recv(), timeout=min(15.0, remaining))
        message = json.loads(raw)
        if not isinstance(message, dict):
            continue
        if message.get("id") != msg_id:
            continue
        if "error" in message:
            err = message["error"]
            detail = err.get("message", err) if isinstance(err, dict) else err
            raise RuntimeError(f"CDP {method} failed: {detail}")
        return message


def _chrome_e2e_lifecycle(event: str) -> None:
    if os.environ.get("MYRM_CHROME_E2E_FOREGROUND") == "1":
        return
    dev_dir = Path(__file__).resolve().parent.parent
    cli = dev_dir / "chrome-e2e" / "cli.sh"
    if not cli.is_file():
        return
    saved = os.environ.get("MYRM_CHROME_E2E_SAVED_FRONTMOST_PID", "")
    args = ["bash", str(cli), "transition", event]
    if saved:
        args.append(saved)
    try:
        subprocess.run(
            args,
            env=os.environ.copy(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


_SETTINGS_HYDRATED_EXPRESSION = """
(() => {
  const deferred = document.querySelector('[data-testid="settings-deferred-loading"]');
  const layout = document.querySelector('[data-testid="settings-layout"]');
  const bodyLen = document.body?.innerText?.length ?? 0;
  if (layout && !deferred) {
    return { clientHydrated: true, hasInput: true, skeleton: false };
  }
  if (
    location.pathname.startsWith('/settings') &&
    !deferred &&
    bodyLen > 40
  ) {
    return { clientHydrated: true, hasInput: true, skeleton: false };
  }
  return { clientHydrated: false, hasInput: false, skeleton: !!deferred };
})()
""".strip()

_WIKI_HYDRATED_EXPRESSION = """
(() => {
  const deferred = document.querySelector('[data-testid="settings-deferred-loading"]');
  const shell = document.querySelector('[data-testid="wiki-settings-shell"]');
  const handlersReady =
    typeof window.__MYRM_E2E_WIKI__?.isHandlersReady === 'function' &&
    window.__MYRM_E2E_WIKI__.isHandlersReady() === true;
  const pitfallPanel = document.querySelector('[data-testid="second-brain-pitfall-panel"]');
  if (shell && handlersReady && !deferred && pitfallPanel) {
    return {
      clientHydrated: true,
      hasInput: true,
      skeleton: false,
      wikiHandlersReady: true,
      wikiPitfallReady: true,
    };
  }
  if (shell && handlersReady && !deferred) {
    return {
      clientHydrated: true,
      hasInput: true,
      skeleton: false,
      wikiHandlersReady: true,
    };
  }
  if (shell && !deferred) {
    return {
      clientHydrated: false,
      hasInput: false,
      skeleton: false,
      wikiHandlersReady: handlersReady,
      hasShell: true,
    };
  }
  return { clientHydrated: false, hasInput: false, skeleton: !!deferred, hasShell: !!shell };
})()
""".strip()


def _hydration_probe_for_url(page_url: str) -> str:
    if "/settings/wiki" in page_url:
        return _WIKI_HYDRATED_EXPRESSION
    if "/settings" in page_url:
        return _SETTINGS_HYDRATED_EXPRESSION
    return _HYDRATED_EXPRESSION


async def _wait_for_hydration(
    ws_url: str,
    page_url: str,
    *,
    timeout_sec: float,
    poll_ms: int,
    skip_navigate: bool = False,
) -> tuple[bool, object]:
    try:
        import websockets
    except ImportError as exc:
        raise RuntimeError(
            "websockets package required — run: cd myrm-agent-server && uv sync"
        ) from exc

    deadline = time.monotonic() + timeout_sec
    hydration_probe = _hydration_probe_for_url(page_url)
    last_probe: object = None

    try:
        async with websockets.connect(
            ws_url, open_timeout=10, max_size=8 * 1024 * 1024
        ) as ws:
            msg_id = 0

            async def next_id() -> int:
                nonlocal msg_id
                msg_id += 1
                return msg_id

            await _cdp_request(ws, await next_id(), "Runtime.enable", deadline=deadline)
            await _cdp_request(ws, await next_id(), "Page.enable", deadline=deadline)
            if e2e_api_base_inject_js is not None:
                await _cdp_request(
                    ws,
                    await next_id(),
                    "Runtime.evaluate",
                    {"expression": e2e_api_base_inject_js(), "returnByValue": True},
                    deadline=deadline,
                )
            if not skip_navigate:
                await _cdp_request(
                    ws,
                    await next_id(),
                    "Page.navigate",
                    {"url": page_url},
                    deadline=deadline,
                )
                _chrome_e2e_lifecycle("warmup-navigate")

            poll_count = 0
            while time.monotonic() < deadline:
                poll_count += 1
                try:
                    if E2E_BRIDGE_INSTALL_JS:
                        await _cdp_request(
                            ws,
                            await next_id(),
                            "Runtime.evaluate",
                            {
                                "expression": E2E_BRIDGE_INSTALL_JS,
                                "returnByValue": True,
                            },
                            deadline=deadline,
                        )
                    result = await _cdp_request(
                        ws,
                        await next_id(),
                        "Runtime.evaluate",
                        {"expression": hydration_probe, "returnByValue": True},
                        deadline=deadline,
                    )
                except (TimeoutError, RuntimeError):
                    await asyncio.sleep(poll_ms / 1000.0)
                    continue

                outer_result = result.get("result")
                inner_result = (
                    outer_result.get("result")
                    if isinstance(outer_result, dict)
                    else None
                )
                value = (
                    inner_result.get("value")
                    if isinstance(inner_result, dict)
                    else None
                )
                last_probe = value
                if _probe_hydrated(value):
                    return True, value
                if poll_count % 10 == 0:
                    _chrome_e2e_lifecycle("warmup-navigate")
                    try:
                        await _cdp_request(
                            ws,
                            await next_id(),
                            "Runtime.evaluate",
                            {
                                "expression": _RESET_CHAT_EXPRESSION,
                                "returnByValue": True,
                            },
                            deadline=deadline,
                        )
                    except (TimeoutError, RuntimeError):
                        pass
                await asyncio.sleep(poll_ms / 1000.0)
    except TimeoutError:
        return False, last_probe
    except Exception as exc:
        return False, {"cdpError": f"{type(exc).__name__}: {exc}"}

    return False, last_probe


async def _close_target(cdp_port: int, target_id: str) -> bool:
    try:
        import websockets
    except ImportError:
        return False

    version = _fetch_json(f"http://127.0.0.1:{cdp_port}/json/version", timeout=5.0)
    if not isinstance(version, dict):
        return False
    browser_ws = version.get("webSocketDebuggerUrl")
    if not isinstance(browser_ws, str):
        return False

    try:
        async with websockets.connect(browser_ws, open_timeout=5) as ws:
            await ws.send(
                json.dumps(
                    {
                        "id": 1,
                        "method": "Target.closeTarget",
                        "params": {"targetId": target_id},
                    }
                )
            )
            raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
            response = json.loads(raw)
            result = response.get("result") if isinstance(response, dict) else None
            if isinstance(result, dict) and result.get("success") is True:
                return True
    except (OSError, asyncio.TimeoutError, json.JSONDecodeError):
        pass

    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{cdp_port}/json/close/{target_id}",
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=3.0) as response:
            response.read()
        return True
    except urllib.error.HTTPError as exc:
        return exc.code == 404
    except (OSError, urllib.error.URLError):
        return False


async def _run_warmup(
    *,
    cdp_port: int,
    page_url: str,
    timeout_sec: float,
    poll_ms: int,
) -> None:
    last_error = "unknown"
    max_attempts = max(
        1,
        int(os.environ.get("MYRM_CLIENT_WARMUP_MAX_ATTEMPTS", "4") or "4"),
    )
    retry_sleep_sec = float(
        os.environ.get("MYRM_CLIENT_WARMUP_RETRY_SLEEP_SEC", "2.0") or "2.0"
    )
    per_target_timeout = min(
        60.0,
        max(20.0, timeout_sec / max(1, max_attempts)),
    )
    for attempt in range(1, max_attempts + 1):
        try:
            # Create directly at the owned route. An about:blank target is visible
            # to idle hygiene before this process can register its targetId and
            # can be reclaimed as a stray tab, closing the page WebSocket during
            # hydration. Target.createTarget performs this navigation atomically.
            candidates = [
                await _create_background_target(cdp_port, initial_url=page_url)
            ]
        except Exception as exc:
            last_error = (
                f"{type(exc).__name__}: {exc or 'no message'} (attempt {attempt})"
            )
            if attempt < max_attempts:
                await asyncio.sleep(retry_sleep_sec)
            continue

        hydrated = False
        for target in candidates:
            ws_url = str(target["webSocketDebuggerUrl"])
            target_id = target.get("id")
            if not isinstance(target_id, str) or not target_id:
                continue
            register_infra_target(target_id, page_url)
            ready = False
            closed = False
            try:
                ready, last_probe = await _wait_for_hydration(
                    ws_url,
                    page_url,
                    timeout_sec=per_target_timeout,
                    poll_ms=poll_ms,
                    skip_navigate=True,
                )
                if not ready:
                    probe_json = json.dumps(
                        last_probe,
                        sort_keys=True,
                        default=str,
                        separators=(",", ":"),
                    )
                    last_error = (
                        f"hydration timeout after {per_target_timeout:.0f}s "
                        f"(attempt {attempt}, target {target_id[:8]}, "
                        f"last_probe={probe_json[:600]})"
                    )
            except TimeoutError:
                last_error = f"CDP session timeout (attempt {attempt})"
            except Exception as exc:
                last_error = (
                    f"{type(exc).__name__}: {exc or 'no message'} "
                    f"(attempt {attempt}, target {target_id[:8]})"
                )
            finally:
                try:
                    closed = await _close_target(cdp_port, target_id)
                finally:
                    if closed:
                        unregister_infra_target(target_id)

            if ready:
                try:
                    from e2e_core.warm_shell_registry import seal_platform_shell

                    # A hydrated target that could not be closed stays physically
                    # alive; record its exact id so the TTL reaper can reclaim it
                    # later. A successfully closed target leaves no residual and
                    # must not be recorded, or the ledger would track a dead id.
                    seal_platform_shell(
                        ui_url=page_url,
                        route_path="/",
                        sealed_target_id="" if closed else target_id,
                    )
                except ImportError:
                    pass
                if closed:
                    return
                last_error = f"hydrated target {target_id} could not be closed"
                hydrated = True
                break

        if hydrated:
            return
        if attempt < max_attempts:
            await asyncio.sleep(retry_sleep_sec)

    raise RuntimeError(last_error)


def main() -> int:
    parser = argparse.ArgumentParser(description="Warm Vite client bundles via CDP.")
    parser.add_argument("--cdp-port", type=int, default=9333)
    parser.add_argument("--url", default=f"{shared_ui_base()}/")
    parser.add_argument("--timeout-sec", type=float, default=120.0)
    parser.add_argument("--poll-ms", type=int, default=500)
    args = parser.parse_args()

    try:
        asyncio.run(
            _run_warmup(
                cdp_port=args.cdp_port,
                page_url=args.url,
                timeout_sec=args.timeout_sec,
                poll_ms=args.poll_ms,
            )
        )
    except urllib.error.URLError as exc:
        print(
            f"CLIENT_WARMUP_FAIL: CDP unreachable on :{args.cdp_port} — {exc}",
            file=sys.stderr,
        )
        return 1
    except RuntimeError as exc:
        print(f"CLIENT_WARMUP_FAIL: {exc}", file=sys.stderr)
        return 1

    print("CLIENT_WARMUP_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
