#!/usr/bin/env python3
"""Advisory design checker for generated frontend sources (command line of the ui-design skill).

[INPUT]
- File or directory paths on the command line (HTML, CSS, JSX, TSX, Vue, Svelte, Astro sources)
- design_rules::Finding, Source, check_sources (POS: the rule engine behind this command: regular expressions over source text, floor rules and finish rules)

[OUTPUT]
- One finding per line as ``path:line: [tier/rule] advice``; ``--json`` prints a JSON list instead
- Exit code 0 unless ``--strict`` is given and a finding exists; 2 when no source can be read

[POS]
Run by the agent in Phase 4 of the ui-design skill and by its live evaluation. Reads the files, hands them to
``design_rules`` and prints the result; the rules themselves live there.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Iterator, Sequence

from design_rules import Finding, Source, check_sources

_SOURCE_SUFFIXES = frozenset({".html", ".htm", ".css", ".scss", ".jsx", ".tsx", ".vue", ".svelte", ".astro"})
_SKIPPED_DIRS = frozenset({"node_modules", ".git", "dist", "build", ".next", ".nuxt", ".svelte-kit", "coverage"})
_MAX_FILES = 200
_MAX_FILE_BYTES = 1_000_000


def _walk(root: Path) -> Iterator[Path]:
    """Files below ``root`` in stable order; pruning skipped directories keeps ``node_modules`` from being walked."""
    for current, directories, files in os.walk(root):
        directories[:] = sorted(name for name in directories if name not in _SKIPPED_DIRS)
        for name in sorted(files):
            yield Path(current, name)


def collect_sources(paths: Sequence[str]) -> list[Source]:
    """Read the given files and every supported source below the given directories, bounded in count and size."""
    sources: list[Source] = []
    for raw in paths:
        root = Path(raw)
        for path in _walk(root) if root.is_dir() else [root]:
            if len(sources) >= _MAX_FILES:
                return sources
            if path.suffix.lower() in _SOURCE_SUFFIXES and path.stat().st_size <= _MAX_FILE_BYTES:
                sources.append(Source(str(path), path.read_text(encoding="utf-8", errors="replace")))
    return sources


def render(findings: Sequence[Finding], as_json: bool) -> str:
    if as_json:
        return json.dumps(
            [
                {
                    "rule": finding.rule.id,
                    "tier": finding.rule.tier,
                    "tell": finding.rule.tell,
                    "path": finding.path,
                    "line": finding.line,
                    "advice": finding.rule.advice,
                }
                for finding in findings
            ],
            indent=2,
        )
    if not findings:
        return "No findings."
    lines = [f"{f.path}:{f.line}: [{f.rule.tier}/{f.rule.id}] {f.rule.advice}" for f in findings]
    lines.append(f"{len(findings)} finding(s). Advisory: ignore any choice the brief, brand or design system fixes.")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Advisory design checker for generated frontend sources.")
    parser.add_argument("paths", nargs="+", help="files or directories to check")
    parser.add_argument("--json", action="store_true", help="print findings as JSON")
    parser.add_argument("--strict", action="store_true", help="exit 1 when any finding exists")
    args = parser.parse_args(argv)
    try:
        sources = collect_sources(args.paths)
    except OSError as error:
        print(f"Cannot read sources: {error}", file=sys.stderr)
        return 2
    if not sources:
        print("No supported source files found.", file=sys.stderr)
        return 2
    findings = check_sources(sources)
    print(render(findings, args.json))
    return 1 if args.strict and findings else 0


if __name__ == "__main__":
    sys.exit(main())
