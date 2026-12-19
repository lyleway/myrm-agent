# archive_checkpoint/

## Overview
Lite-LLM archive summary checkpoints for pruned tool outputs. Persists bounded summaries into EpisodicMemory and exposes hooks for ledger/SSE notification.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `types.py` | Core | `ARCHIVE_CHECKPOINT_EVENT_TYPE`, `ArchiveCheckpointRecord` DTO | ✅ |
| `store.py` | Core | `ArchiveCheckpointStore` Protocol + `EpisodicMemoryArchiveCheckpointStore` + `list_recent_checkpoints` scroll helper | ✅ |
| `summary_service.py` | Core | `ArchiveSummaryService` bounded async dispatch + TaskMetrics telemetry; the summary call is tagged out of the messages stream of the run that spawned its task (`infra.internal_call`), so a checkpoint's text never reaches the user as part of the answer | ✅ |
| `__init__.py` | Package | Public exports | ✅ |

## Key Dependencies

- `toolkits.memory.manager` (EpisodicMemory persistence)
- `infra.schemas.CacheTtlPruneConfig` (queue/concurrency limits)
- `infra.internal_call.internal_call_config` (keeps the summary call out of the run's messages stream)
- `tracking.task_metrics` (archive_summary counters)
