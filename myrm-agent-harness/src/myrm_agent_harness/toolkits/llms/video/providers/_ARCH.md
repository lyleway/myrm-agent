# providers/

## Overview
Video generation providers — pluggable backends for video generation. An adapter implements one vendor's protocol as four hooks (`submit`, `poll`, `retrieve`, `cancel`); `VideoGenerationProvider.generate` hands them to `video/job_runner.py`, which owns retry, deadline and cancel policy. Only fal, Qwen and Volcengine document a cancel interface, so only they override `cancel`.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Video generation providers — pluggable backends for video generation. | — |
| _download.py | Internal | Downloads a finished video from a provider-returned URL through the SSRF shield with the size cap, optionally with the header a provider's own host needs; a failed download is an httpx status error. | ✅ |
| _image_utils.py | Internal | Shared image encoding utilities for video generation providers. | ✅ |
| base.py | Core | Abstract base class (the four hooks, the run deadline a provider can set a minimum for, and the final `generate` template that runs them through the job runner) and registry for video generation providers. | ✅ |
| fal_provider.py | Core | FAL.ai (FLUX.3 Video, Kling, Luma) video generation provider; cancels through the queue's cancel URL. | ✅ |
| google_provider.py | Core | Google Gemini Omni video generation provider: one Interactions API call renders the video, a Files API state poll and a key-authenticated download deliver it; its run deadline never drops below 900 s because the one call answers only when the video is done; the key is only ever sent to the configured Google host. | ✅ |
| minimax_provider.py | Core | MiniMax Hailuo video generation provider. | ✅ |
| qwen_provider.py | Core | Qwen (Tongyi Wanxiang) video generation provider; cancels a still-queued task. | ✅ |
| registry.py | Core | Global provider registry with lazy initialization of built-in providers; each is referenced as a literal `module:Class` string so static reachability analysis sees it. | ✅ |
| volcengine_provider.py | Core | Volcengine (ByteDance Ark) Seedance 2.0 video generation provider; cancels a still-queued task. | ✅ |
| xai_provider.py | Core | xAI Grok Imagine video generation provider. | ✅ |
