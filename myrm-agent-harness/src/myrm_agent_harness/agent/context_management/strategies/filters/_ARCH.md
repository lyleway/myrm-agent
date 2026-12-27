# filters/

## Overview
Filters module.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Filters module. | — |
| base.py | Core | Filter base class definition. Defines the filter interface (BaseFilter), data structures (FilterCont | ✅ |
| head_tail_filter.py | Core | Head/tail preview filter. Cuts a tool result without structure worth extracting down to its real first and last lines. | ✅ |
| structural_filter.py | Core | Structural data filter. Extracts structure from JSON/XML/code/CSV/YAML/log files using pure code wit | ✅ |

## Key Dependencies

- `utils`
