# _media_shared/

## Overview
Provider mode-capability types and the normalization engine that video generation uses to fit requested parameters to the values a provider supports, plus the classification of failed provider calls that decides what a media engine may send or read again and whether a failure of the tool gateway may go over the user's own key.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Provider mode-capability types and the normalization engine that video generation uses to fit requested parameters to the values a provider supports, plus the classification of failed provider calls that decides what a media engine may send or read again and whether a failure of the tool gateway may go over the user's own key. | — |
| normalization.py | Core | Snaps a requested aspect ratio, size and duration to the closest values a provider mode declares as supported and reports each adjustment as a NormalizationRecord; video/generator.py applies it for providers that declare mode capabilities. | ✅ |
| types.py | Config | Defines the contract between provider capability declarations and the normalization engine. | — |
| upstream_failures.py | Core | Classifies a failed paid submission (never accepted, refused, or possibly accepted), a failed read of an accepted job (transient or not), and a failed call through the tool gateway (billed nothing or not). A gateway call billed nothing only when the request never left the client or the gateway's HTTP answer was 402 or a 5xx; the status and the exception type decide, never the message, and a status inside a successful answer counts for nothing. An engine sends a submission again only when that cannot create a second paid job, except for the gateway bypass over the user's own key, which costs no retry. | ✅ |

## Key Dependencies

- `types.py` and `normalization.py` use the standard library only.
- `upstream_failures.py` depends on `httpx` for the exception types the engines' HTTP calls raise.
