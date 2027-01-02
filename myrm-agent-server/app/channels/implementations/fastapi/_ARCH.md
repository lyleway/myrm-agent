# fastapi/

## Overview
Out-of-the-box FastAPI implementation. Users can directly use these

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Out-of-the-box FastAPI implementation. Users can directly use these | ✅ |
| adapters.py | Core | Adapter layer for FastAPI. Converts FastAPI-specific request/response objects | ✅ |
| registrar.py | Core | Framework-layer implementation of route registration for FastAPI. Enforces path security, auth/rate-limit wrapping and CORS; when given a `StableRouteStore` each route is served through a stable proxy slot whose handler is swapped atomically on channel reload, and `commit()` applies staged bindings only after `register_routes` succeeds. `_dispatch` checks `route_guard` before rate limiting and answers 404/503 when the live channel is missing or not RUNNING. | ✅ |
| registry.py | Core | Orchestration layer for channel route registration. Discovers channels on the bus and keeps a persistent `ChannelRouteRegistry` whose `sync_channel`/`drop_channel` are called by the gateway lifecycle hook on register, add, swap and remove; routes keep their stable FastAPI path while the handler follows the live channel instance, and removed/failed channels answer 503 or 404 instead of leaking an old closure. | ✅ |
