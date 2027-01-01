# browser/

## Overview
Browser toolkit public entry point. Aggregates and exports the module's core API

Detailed design: [BROWSER_SYSTEM.md](BROWSER_SYSTEM.md)

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Browser toolkit public entry point. Aggregates and exports the module's core API; lazily exported symbols (`_LAZY_MODULES`) are mirrored in the `TYPE_CHECKING` imports so type checkers see the real types (`tests/toolkits/browser/test_browser_facade_exports.py` enforces both views agree) | ✅ |
| __main__.py | Internal | CLI entry point for browser toolkit diagnostics. | ✅ |
| exceptions.py | Core | Exception hierarchy definition. `EngineUnavailableError` (a `BrowserLaunchError`) marks an engine switch refused before any session state changed. RefNotFoundError provides structured diagnostic info, including recovery suggestions chosen by how the URL moved (classified by `utils/url_change.py`); `BrowserNavigationError` takes its recovery steps from `utils/navigation_recovery.py`; message + format_for_llm output are redacted at construction to keep query-string credentials out of LLM tool errors; each piece that other pieces follow closes the private key it stops inside (`redact_closed_text`). | ✅ |
| observability.py | Core | Observability module for the browser toolkit. Provides video recording configuration and cleanup (`cleanup_recording`: the videos of a session's unreported pages are always deleted; the reported page's video is kept or deleted by task status, and a missing path is logged, never replaced by a guessed file), and progress notifications. | ✅ |
| process_owner.py | Core | Ownership stamp `MYRM_BROWSER_OWNER=<pid>:<start_ms>` carried by every Chromium the toolkit launches (`owner_stamp_env` is merged into the browser's own launch env, never into the host process environment, so unrelated subprocesses cannot inherit it) and `read_owner_state`, which classifies any process as unstamped / owner alive / owner gone / unknown (unreadable or malformed stamps are never treated as leftovers; an environment read that raises psutil's macOS `SystemError` counts as unreadable). Start times come from `utils/process_start.py`, which removes the boot time on Linux, where psutil derives them from the wall clock, so a clock step never makes a live owner look gone. The stamp reaches whatever a browser starts, an application it opens included, so it proves who launched a process and not what it is. Stamped by `pool` and the doctor launch probe, judged by `doctor/orphans` (owner gone and a Chromium binary); `pool` and `orphans` do not import each other | ✅ |
| recording_manager.py | Core | Unified browser recording manager. Provides lifecycle management and file management | ✅ |
| url_routing.py | Core | URL routing for hybrid private/public network navigation. Detects private URLs for Extension Bridge fallback in sandbox mode. | ✅ |

| Submodule | Description |
|-----------|-------------|
| action_capture/ | DOM action recorder for the server Browser Skill Recording Wizard — captures click/fill/select/press/hover/navigate into ActionStep sequences via injected JS. |
| captcha/ | CAPTCHA detection and coordination subpackage. Provides Protocol-based pluggable solver architecture, HTML regex detector, asyncio.Event state machine coordinator, and default ManualSolver. Integrated into BrowserSession.navigate(). |
| diff/ | Screenshot diff utilities — unified comparison system. |
| doctor/ | Pre-flight diagnostics and health checks. Facade + checks/launch_check/orphan_check/orphans/sandboxes/profiles/report submodules. |
| domain_filter/ | Deep domain filtering, resource blocking, and ad/tracker domain blocking. Four-layer defense: CSP + route interception + JS hardening + CDP audit. `__init__.py` exposes DomainAllowlist/install_domain_filter; `scripts.py` holds the CSP and hardening init scripts; `agent_world.py` runs both in the world the agent's own JavaScript runs in; `ad_domains.py` lazily loads the bundled `assets/ad_domains.txt` (~3500 domains). |
| domain_skills/ | Builtin domain skills — per-site manifests (domains, tool metadata) plus the static registry `builtin.BUILTIN_DOMAIN_TOOLS`, the only source of runnable domain tools (`run_site_tool`). Includes skill packs such as x-com. |
| spa_tracker/ | Page-side SPA tracker script: numbers fetch/XHR requests, marks where a user gesture began, and reports when routing, DOM mutations and requests have been quiet; read by `wait/`. |
| navigation/ | Page navigation utility (Navigator) + Playwright document SSRF guard. `ssrf_guard.py` registers document-level route interception during goto and judges the redirect chain after load; local mode admits only explicitly navigated private origins (cloud metadata never). Non-timeout navigation failures are wrapped into BrowserNavigationError (intelligent diagnostics); SSRF blocks propagate unchanged. |
| pool/ | Global browser resource pool. Manages Browser/Context/Page three-layer resources, implementing zero- |
| session/ | Browser session components. |
| session_vault/ | AES-256-GCM encrypted session storage. `__init__.py` exposes SessionVault + entry/summary/metrics types + exception hierarchy; `backends/` holds pluggable storage backends (file/cloud protocol). |
| snapshot/ | Snapshot module. One native `aria_snapshot(mode="ai")` call per page capture (frames and open shadow roots included), parsed, masked, marked and rendered; every ref is the browser's own element reference. |
| tools/ | API layer of the browser toolkit. Maps BrowserSession capabilities to 8 LangChain @tool functions (incl. execute_script, which runs its scripts in an isolated Monty worker), |
| utils/ | Shared utilities and constants (e.g., selectors, proxy error detection). |
| wait/ | Page wait strategies. `__init__.py` exposes wait_for_page_ready + WaitStrategy/WaitMetrics; `_impl.py` holds 4 strategy implementations, `_types.py` the type definitions, `_dom_stable_js.py` the DOM stability JS generator, `_action_settle.py` the wait an interaction ends with (only the requests the action started). |

## Key Dependencies

- `core/security/credential_vault` — `fill_credential` resolves password/TOTP by label (secrets never in LLM context)
- `core/security/guards/ssrf`, `core/security/audit`, `core/security/detection/content_boundary`
- `infra.data_dir` (state root of the recording logs)
- `utils/process_start` — a process's start time that stays comparable across system clock adjustments (`process_owner.py`)
- Optional extra `[browser]`: `patchright`, `camoufox` (version floor pinned in `pyproject.toml`; the ~1.2 GB browser build is a separate manual install, see `pool/camoufox_availability.py`), `orjson` (`session_vault/__init__.py`, `session/session_persistence.py`)
