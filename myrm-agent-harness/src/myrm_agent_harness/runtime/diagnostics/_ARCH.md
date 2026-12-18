# diagnostics/

Doctor concurrent diagnostics and compliance self-audit engine.

| File | Role |
| --- | --- |
| `__init__.py` | Package entrypoint |
| `doctor.py` | Global Doctor — async-parallel environment checks & secrets hygiene; the compliance row appears only when the embedder passes `compliance_checks` (an audit of no checks passes vacuously, so the Doctor never runs one on its own) |
| `doctor_cli.py` | CLI formatter for doctor reports (grouped by environment/system/security/llm/browser) |
| `compliance.py` | Capability eviction compliance self-audit: the six-question report and score; the checks come from the business layer through `custom_checks` (the tool safety records live with the agent that routed them, so the engine audits no registry of its own); a report built from no checks is vacuously compliant, so it is no evidence |
