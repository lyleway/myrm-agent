# video/

## Overview
Video generation module — multi-provider video generation with failover. Generation is the async task path: `async_video_engine.py` enqueues, a worker runs `generator.py`, which gives each config one provider run (`job_runner.py`): the paid submission goes out once, and everything after it works on the accepted job. Sora is not a provider: its models are retired and the vendor names no replacement; reopen when it does or another video provider is added.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Video generation module — multi-provider video generation with failover. | ✅ |
| `_helpers.py` | Internal | Used by generator.py for failure classification (a provider's content-safety refusal becomes ModerationBlockedError), error formatting and content validation. | ✅ |
| `_overrides.py` | Internal | Pure `sanitize_overrides`: fits aspect ratio, resolution, duration, audio and reference inputs to what a provider declares, reporting ignored overrides and normalizations. | ✅ |
| `generator.py` | Core | Video generation orchestrator: one provider run per config, a failure names the upstream job it left behind, ModerationBlockedError fast-fail dispatch; stores the winning result once through the primary media callback (fail-closed). | ✅ |
| `job_runner.py` | Core | Runs one provider job from submission to the downloaded video: only the submission is sent again, and only after a failure that proves the provider never took it; status reads and downloads repeat on the same job id; the provider's run deadline leaves the job and its id to the caller (or, when it cuts the submission off, an uncertain outcome the failure note reports); an abort asks the provider to cancel it within a few seconds. | ✅ |
| `models.py` | Core | Pure data types with no business logic: requests, the upstream job and its status, the trace a run fills about its job, ModerationBlockedError and ProviderCapabilities. | ✅ |
| `async_video_engine.py` | Core | Async enqueue adapter: returns the task id of the created video task; the worker's backstop deadline adds up the run deadline of every config the request will try, so it never preempts a provider run. | ✅ |
| `video_engine.py` | Core | Provider discovery (`list_providers`) for the server `media_tools/` adapter. | ✅ |

| Submodule | Description |
|-----------|-------------|
| providers/ | Video generation providers — pluggable backends for video generation. |

## Key Dependencies

- `core.security.http.secure_fetch` (secure_get/secure_request for result URL downloads in the providers, with `max_content_length` cap and `ContentTooLargeError` handling)
- `_media_shared.upstream_failures` (which failed submissions may be sent again and which failed reads may be repeated; shared with the image engine)
- `core`
