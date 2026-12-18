# ingress/

Wiki raw ingress SSOT — browser clip and URL markdown asset localization before `publish_raw`.

## File Index

| File | Role | Description | I/O/P |
| --- | --- | --- | --- |
| `types.py` | Types | `ClipMode`, `ClipRejectReason`, `ClipAssetInput`, `ClipIngressRequest`, `UrlMarkdownIngressRequest`, `ClipIngressResult` | ✅ |
| `clip_fidelity.py` | Core | `evaluate_clip_markdown` → `ClipEvaluation`: `EMPTY_BODY` / `NAVIGATION_ONLY` verdict from link-row share and pruned-text retention (pure, no I/O); the thresholds' single home | ✅ |
| `wikiignore.py` | Core | Vault `.wikiignore` load/write + gitignore-like pattern matching | ✅ |
| `asset_store.py` | Core | Clip asset bytes → `wiki/assets/` hash store; markdown image rewrite + public URL fetch (images are read with the linear scan of `utils.markdown_links`) | ✅ |
| `publish.py` | Core | `publish_clip_ingress` (judges the clip first, then stores raw), `publish_url_markdown_ingress` → `raw_gate.publish_raw` (whether a body embeds an image is read with the same linear scan) | ✅ |
| `video_segment_parser.py` | Core | Subtitle segment parsing, sliding-window merging, and markdown synthesis | ✅ |
| `video_ingress.py` | Core | `publish_video_url_ingress`, `publish_media_ingress` → `raw_gate.publish_raw`; `VideoTranscriptUnavailableError` when a video URL yields no readable subtitles | ✅ |
| `__init__.py` | Package | Public exports | ✅ |

## Callers

| Caller | Entry | `publish_raw` caller |
| --- | --- | --- |
| Browser extension | server `clip/runner` → `publish_clip_ingress` | `extension` |
| Agent URL ingest | `wiki_agent_tools` → `publish_url_markdown_ingress` | `agent` |
| Settings video import | server `wiki/routes/video_import` → `publish_video_url_ingress` | `settings` |
| Settings import scan | `WikiStructure.scan_folder` → `.wikiignore` filter | — |

## Key Dependencies

- `pipeline.raw_gate` (`publish_raw`, `RawGateCaller`, extension re-clip replace via `replace_source_url`)
- `core.structure` (`WikiStructure`, raw path resolution)
- `toolkits.web_fetch` (`MarkdownGenerator`; `ContentPruningFilter` yields the pruned text the clip judgement reads)

## Clip judgement

- `publish_clip_ingress` judges the body with `clip_fidelity.evaluate_clip_markdown` before any asset or file is written. `EMPTY_BODY` applies to every source and mode. `NAVIGATION_ONLY` applies only to a full-page clip converted from HTML of at most `PRUNE_MAX_HTML_BYTES` (UTF-8): the pruner left under 10% of the raw body rows and at least half of the raw text is link rows. Selections, caller-supplied Markdown and larger pages carry no pruned text and are never navigation-only.
- A rejected clip returns `rejected_reason` with `written=False` and an empty `relative_path`; no raw file, no asset, nothing for the callers to queue.
- What is stored is always the raw conversion; the pruned text is a signal and is discarded after the judgement.
- Conversion and judgement run in a worker thread. Every full-page judgement logs one INFO line (`Clip judged: verdict=… link_share=… retention=…`) for re-measuring the thresholds.
- The two thresholds and `PRUNE_MAX_HTML_BYTES` live only in `clip_fidelity.py`, and the judgement stays on the server: the extension has neither the converter nor the pruner, so a judgement there would need a second copy of the thresholds. Fixtures lock them — Markdown cases, threshold boundaries and hand-written page shapes run through the real converter and pruner (`tests/toolkits/wiki/pipeline/test_clip_fidelity.py`, `clip_page_shapes.py`). A converter or pruner change that flips a fixture's verdict fails the test; recalibrate the thresholds in the same commit instead of editing the fixture.

## Clip path defaults

- Default raw path: `clips/{YYYY-MM}/web_{sha12(source_url)}.md` (title in frontmatter only).
- Asset pipeline: multipart Track A → `localize_public_markdown_images` Track B for remaining refs.
- Re-clip: extension + matching frontmatter `source_url` replaces existing raw at stable path.
