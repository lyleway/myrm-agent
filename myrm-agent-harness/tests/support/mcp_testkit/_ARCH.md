# tests/support/mcp_testkit/

## Overview

Pytest-only helpers that run real MCP servers and launch gates for the transport, TLS, launch-gate, caller-cancellation and tool-annotation tests. Not shipped in the harness wheel.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `live_server.py` | Core | Real uvicorn-hosted MCP servers (SSE / streamable HTTP, optionally TLS or mTLS) on pre-bound loopback ports, exposing echo/add tools and optional `initialize` instructions; single bootstrap shared by every live transport test | ✅ |
| `tls_pki.py` | Core | Throwaway PKI (private CA, rogue CA, server leaf, plain and passphrase-encrypted client leaf) whose chains satisfy Python 3.13 strict X.509 verification, `generate_inspection_chain` (a chain shaped like a TLS-inspection proxy's: CA `basicConstraints` not critical, so strict OpenSSL rejects it, with selectable server names and an optionally expired leaf), plus the TLS-rejection error-text markers | ✅ |
| `launch_gates.py` | Core | Patch targets and `RecordingTrustGate` for the stdio launch gates (workspace trust + OSV malware check) shared by actor and enumeration tests | ✅ |
| `cancel_probe_server.py` | Core | Real MCP server (runnable as a stdio script, importable for HTTP) whose `slow` tool writes `started` and, when the server cancels it, `cancelled` marker files, plus a `fast` tool; lets caller-cancellation tests prove the cancel reached the server over every transport | ✅ |
| `annotations_probe_server.py` | Core | Real MCP server (runnable as a stdio script, importable for HTTP) with one tool per declaration shape (honest read-only, read-only that writes, destructive, contradictory, open-world, idempotent-only, undeclared) plus a writer/reader pair over a shared item file; `DECLARED` states what each tool declares, in the host's own spelling | ✅ |
| `auth_gate.py` | Core | `BearerGate`: an ASGI wrapper that answers `401` with a `WWW-Authenticate` challenge unless the request's `Authorization` header value is in a mutable `accepted` set (a `None` in it admits requests that carry no header), and records what every request presented and was answered with, so a test can expire, rotate or restore a credential on a real MCP server over either HTTP transport | ✅ |
| `gated_pool.py` | Core | `serve_gated`: the probe server (or another `MCPServer`) behind a `BearerGate`, seen through a fresh production pool over streamable HTTP or SSE, with a fixed `Authorization` header or an auth provider; `MutableCredential` (a provider whose current value a test edits, as the user's stored token is; no value means no header) `OwnedCredential` (a `MutableCredential` that belongs to one agent and presents `Bearer <agent>`), `GatedPool.presenting(provider)` (the same server asked for by another provider) and `GatedPool.tool(name)` / `echo()` to connect and fetch a tool | ✅ |
| `memory_token_store.py` | Core | `MemoryTokenStore`: an in-memory MCP OAuth token store that answers each refresh exchange with the next scripted outcome (a new token, a typed failure, or an exception) and then with a standing `repeat` outcome a test changes to take the issuer down or bring it back, and counts reads, exchanges and deletions, so provider tests run against real state instead of a mock | ✅ |
| `probe_connection.py` | Core | `connect_probe_server`: the probe server over stdio, streamable HTTP or SSE seen through the production connection pool, as `ProbeServer` (processed tools keyed by declared name, the skill name, the model-facing call name, `register()` to repeat the pool's registration after `tests/conftest.py` empties the registry) | ✅ |

## Key Dependencies

- `uvicorn`, `mcp.server.mcpserver`, `cryptography` (real listeners, protocol servers, certificate material)
- `tests.support.sse_shutdown_flag::reset_sse_shutdown_flag` (per-server teardown)
- Used by `tests/toolkits/mcp/`; `tls_pki.py` is also used by `tests/integration/test_tls_certificate_rejection_integration.py`, `tests/integration/test_enterprise_tls_compat_integration.py`, `tests/integration/test_enterprise_tls_entrypoints_integration.py` and `tests/toolkits/browser/pool/test_certificate_verification_integration.py`; `cancel_probe_server.py` and `annotations_probe_server.py` are also launched as stdio scripts, so they import only the standard library and `mcp`
