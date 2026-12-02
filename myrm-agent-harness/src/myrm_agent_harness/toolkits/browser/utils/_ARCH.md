# utils/

## Overview
Shared utilities and constants for the browser toolkit.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Exports utility components. | ✅ |
| selectors.py | Core | Shared CSS selectors (e.g., PASSWORD_FIELD_SELECTOR). | ✅ |
| proxy_error.py | Core | Proxy and network error pattern detection for browser navigation diagnostics | ✅ |
| navigation_recovery.py | Core | `navigation_recovery_suggestions(status_code, error_text)` — maps the HTTP status and Chromium `net::ERR_*` text of a failed navigation to the Agent's recovery steps (404/403/500/other 4xx-5xx, DNS, refused, timed out, egress refusal, rejected certificate; a generic set otherwise). Called once by `BrowserNavigationError`; self-contained, so `exceptions.py` can import it without a cycle. | ✅ |
| url_change.py | Core | `classify_url_change(last_url, current_url)` — tells how a tab's URL moved between two observations (`path` / `query` / `hash` / `none`; scheme and host compare case-insensitively, a trailing slash does not count) and returns both URLs normalized. `RefNotFoundError` (its recovery hint) and the `browser_interact` batch navigation guard both call it, so a step is judged against one rule; self-contained, so `exceptions.py` can import it without a cycle. | ✅ |
| private_origins.py | Core | `private_origin_grants(context)` — per-`BrowserContext` registry (weak-keyed) of the private origins a local-mode session navigated to explicitly; shared by the navigation guard and the context filter so both judge a hop against the same grants. | ✅ |
| timeout.py | Core | Timeout detection helper: recognizes both builtin and patchright `TimeoutError` (which do not share a base class). | ✅ |
| page_health.py | Core | Bounded browser and page health primitives: `abort_pending_navigation` (CDP `Page.stopLoading` first, `window.stop()` fallback), `probe_alive` (page) and `probe_browser_alive` (browser process, `Browser.getVersion`; raises `DriverClosedError` when the Playwright driver behind the browser has exited, the one failure that is conclusive), `is_driver_closed_error` (tells that failure from any other by its message, the only thing patchright gives, read along the whole `__cause__`/`__context__` chain so a failure wrapped by the caller, such as the ARIA snapshot, still reads as one), `close_page_bounded` / `detach_cdp_bounded` (teardown), `PageUnresponsiveError`. Every call carries its own bound because page-level commands hang without one on a stalled or spinning page. | ✅ |
