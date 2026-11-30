# spa_tracker/

## Overview
Page-side SPA tracker for the browser toolkit: the script every pooled context registers as an init script (`pool/context_factory.py`), so the browser runs it in every document of the context before the page's own scripts (a popup that keeps its opener can run its first script first; see `BROWSER_SYSTEM.md` §10).

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Re-exports `get_spa_tracker_script`. | — |
| `loader.py` | Core | Loads and caches `tracker.js` for the context factory, which registers it as an init script. A page whose `script-src` policy forbids inline script still receives it (pinned by `tests/toolkits/browser/test_post_action_settle_integration.py`). | ✅ |
| `tracker.js` | Resource | The tracker `window.__myrm_spa_state`, initialised once per window. It numbers every fetch/XHR (`requestSeq`; in-flight ids in `pending`; `lastRequestEnd`), leaves out fetches whose URL path has a noise segment (ping, heartbeat, analytics, metrics, track, log, ws, socket, socket.io; whole segments only, so `/login` and `/tracking` are tracked; XHR is always tracked), and marks where each user gesture began (`gestureSeq`, `gestureTime`: the first input event after 400 ms without one). Consumers: `wait/_action_settle.py` (the requests an interaction waits for) and the SPA-stable probe in `wait/_impl.py` (`inflightRequests`, `stable`). | — |

## Key Dependencies

- Standard library only; `pool/context_factory.py` is the consumer that registers the script.
