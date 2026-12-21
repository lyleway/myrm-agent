# browser_sessions/

## Overview

REST endpoints for managing saved browser login sessions (encrypted by SessionVault).
Lists session metadata and deletes individual sessions (global vault only; the per-agent vaults are not listed), and triggers expired session cleanup (global vault and every agent vault).
Never exposes raw storage_state (cookies/localStorage) — only metadata summaries.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Module entry — exports `router` | — |
| `router.py` | Core | REST endpoints: saved-session list and delete (global vault only) + expired-session cleanup (every vault) | ✅ |

## Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/browser/sessions` | List the global vault's saved sessions (metadata only) |
| DELETE | `/browser/sessions/{domain}` | Delete a specific saved session from the global vault |
| POST | `/browser/sessions/cleanup` | Remove expired sessions from the global vault and every agent vault |

## Dependencies

- `app.core.security.browser_vault::get_global_session_vault` — global SessionVault singleton
- `app.core.security.browser_vault::cleanup_all_vaults` — expired-session sweep across all vaults
- `myrm_agent_harness.toolkits.browser.session_vault::SessionVault` — encrypted session storage engine
