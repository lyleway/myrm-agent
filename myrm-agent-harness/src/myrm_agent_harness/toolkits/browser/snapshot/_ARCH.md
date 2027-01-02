# snapshot/

## Overview
Snapshot module. One `aria_snapshot(mode="ai")` call returns the ARIA text of the whole page (frames and open shadow roots included) with the browser's own reference on every element. The layers parse it, mask secrets, mark what an open layer covers, measure where addressable elements are and render it; no ref is ever derived here, so a ref names the same element in every capture of the same document. The browser resolves a ref against its latest snapshot only, so a capture also reports which refs it still resolves (a region or an open layer leaves the rest out) and `restore_page_refs` captures the whole page again for them; an iframe that stops answering holds a capture up until its deadline (10 s unless the caller passes a shorter `timeout_ms`; the text comes back without the iframe) and a capture that took long is logged. The design is in [BROWSER_SYSTEM.md](../BROWSER_SYSTEM.md).

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Snapshot module. Re-exports the single page-level capture, `restore_page_refs`, the pipeline data types and the layers. | ✅ |
| aria_acquisition.py | Core | Layer 1 and the single entry point `capture_page_snapshot`: the page's native ARIA text (one browser call with the caller's deadline, 10 s by default; a capture that took long is logged), masking by exact text (`_mask_secrets`): the values of password fields (a textbox the browser reports as one, fail-closed) and every value a fill wrote into the page's browser context, in any element, a plain input, a revealed copy or static text alike, the blocking marks, what the browser still resolves by ref afterwards (`PageCapture.reach`), then the layers below. `restore_page_refs` is the whole-page capture whose text is dropped. | ✅ |
| aria_parser.py | Core | Layer 2: line parser of the native text and `node_label` (what recognises an element: its accessible name, else the text it shows). Total (an unknown line becomes a `text` node), never infers a type, never raises. | ✅ |
| aria_roles.py | Core | Role classes (interactive / content / structural), the value roles whose text is a value and never a label, and which nodes a snapshot scope hands refs to. | ✅ |
| aria_enhancer.py | Core | Layer 3: addressable refs (the browser's own) with their role and label, `[blocked]` marks, hover hints, page-absolute boxes and semantic positions. | ✅ |
| aria_renderer.py | Core | Layer 4: the browser's notation as text and `compact`; applies the token budget through `aria_budget` and ends a cut text with a line that counts the lines left out. | ✅ |
| aria_budget.py | Core | What a token budget keeps: the printed lines the model needs most (the page's own content and every ref before navigation and footers), each with the ancestors that keep its nesting; a line that does not fit is skipped so a cheaper one can still be kept. | ✅ |
| aria_types.py | Config | Pipeline data types: `AriaNode`, `EnhancedNode`, `RefInfo`, `RefReach` (what a capture of part of the page leaves resolvable, with the top frame's number), `BBox`, `SnapshotMeta`, `ViewportMetrics`, and `parse_ref`, the frame and element number a ref spells. | ✅ |
| element_detectors.py | Core | Page-side detectors that complete the native text: the blocking layer (and the refs inside it), hover surfaces. Best-effort: a failure means nothing detected. | ✅ |
| detector_scripts.py | Core | Browser-side script constants for the detectors: the blocking layer (drawn, and modal or hiding most of the controls outside it) and hover surfaces. | ✅ |
