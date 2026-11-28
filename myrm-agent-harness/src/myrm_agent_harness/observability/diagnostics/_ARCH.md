# observability/diagnostics/

## Overview
Framework-level self-inspection and health-check protocol. Supports structured issue metadata (measured/expected/cause) and sensitive information redaction for API responses.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Unified diagnostic protocol entry point with probe auto-registration. | ✅ |
| manager.py | Core | Provides register_diagnostic, register_protocol, run_all_diagnostics; every hook runs under `DIAGNOSTIC_HOOK_TIMEOUT_S`, and a timeout or crash becomes a `fail` report with neutral wording (no deadlock claim, no restart advice). | ✅ |
| probes.py | Core | Health diagnostic probes registered in probe order: Network (staggered first-win race over fallback URLs; a blocked endpoint cannot hide a working connection, and the probe's own budget stays below the hook limit), WorkspaceStorage (incl. ripgrep warn), Database (file guards and a bounded `quick_check`; the wiki FTS5 index is rebuilt when damaged and reported as busy, not damaged, while another connection holds its write lock), Qdrant (defined in `vector_probe.py`), Tokenizer, HookSystem, DesktopControl (defined in `desktop_probe.py`), TraceExportAudit (defined in `trace_probe.py`). Server wiring: `test_doctor.py::test_desktop_control_probe_in_doctor`. | ✅ |
| desktop_probe.py | Core | Doctor `DesktopControl` probe `check_desktop_permissions_health` (registered through `probes.py`): OS grants + capturable via `check_permissions(probe_capture=True)`; PASS only when `PermissionStatus.capture_ready`; WARN `WARN_DESKTOP_CAPTURE_NOT_READY` / missing; deeplink meta; a cloud sandbox reports its visual-desktop (VNC) entitlement instead of local grants. Permissions API: `tests/api/webui/test_desktop_permissions.py`; desktop health: `tests/observability/test_probes.py::TestCheckDesktopPermissionsHealth`. | ✅ |
| vector_probe.py | Core | Doctor `VectorDB` probe `check_qdrant_health` (registered through `probes.py`): FAIL `ERR_VECTOR_STORE_ON_MEMORY_FALLBACK` (hosts map the code to a localized message) while an embedded Qdrant store runs on the in-memory fallback (`embedded_fallback_paths()`), otherwise verifies the Qdrant library can initialize a throwaway in-memory store. `message` / `fix_suggestion` name no backend and carry no raw exception; the exception text travels in `detail` (the technical part hosts show on demand) and goes to the log. | ✅ |
| trace_probe.py | Core | Doctor `TraceExportAudit` probe `check_local_trace_export_audit` (registered through `probes.py`): in local-trace-only mode every configured OTLP endpoint, general and per-signal, must name a local host (`is_local_endpoint` on the parsed host, not a prefix of the raw variable), otherwise FAIL `ERR_TRACE_REMOTE_LEAK_RISK` naming the credential-redacted endpoint; outside that mode it passes and reports the redacted endpoint. | ✅ |
| system_resources.py | Core | Host-level resource probe `check_system_resources`: CPU / memory / PID utilization. Reads cgroup v1/v2 pids counters (`pids.current` / `pids.max`) with psutil fallback for local single-machine deployments; PID warn >70% / fail >=90% with browser process attribution. | ✅ |
| system_exhaustion.py | Core | Host-level system resource exhaustion probe `check_system_exhaustion`: Swap / Pagefile pressure, Linux CommitLimit saturation, and system/process file descriptor (FD / Handle) leaks. A nearly full swap fails only while available physical memory is also under 10% (macOS sizes swap on demand, so full swap alone is a warning); typed snapshot `SystemExhaustionSnapshot`. | ✅ |
| supply_chain.py | Core | Runtime dependency and supply chain security probe `check_supply_chain_health` (installed package scanning against offline advisories and OSV.dev; advisories are rated by id alone, so malware is critical and CVE severities are not resolved within the probe's time limit). | ✅ |
| protocols.py | Core | Provides HealthReport (with measured/expected/cause fields), DiagnosticProtocol, redact_health_report. | ✅ |
| gateway_health.py | Core | Gateway runtime vitals probe (event loop lag, process RSS, asyncio task count), zero-payload redacted health DTO, and OTLP delivery detection (`OtlpHealth`: configured, connected by measured delivery of the latest export, failing signals; read from the telemetry posture, so a collector that refuses batches is never reported connected). Registered into `/health/doctor`. | ✅ |

## Key Dependencies

- `toolkits` (via probes — vector, retriever, web_search, llms)
- `infra.data_dir` (probes: the state root under the storage and database health checks)
