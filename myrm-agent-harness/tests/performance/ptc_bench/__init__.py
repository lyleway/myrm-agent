"""PTC benchmark: offline quick measurement, end-to-end arm comparison and wire drift report (pytest- and CLI-driven).

[INPUT]
- (none)

[OUTPUT]
- (package marker; run ``python -m tests.performance.ptc_bench --help``)

[POS]
Measurement tooling for PTC tool routing. Not shipped with the package and not wired into any production path: removing
this directory removes every benchmark switch with it.
"""
