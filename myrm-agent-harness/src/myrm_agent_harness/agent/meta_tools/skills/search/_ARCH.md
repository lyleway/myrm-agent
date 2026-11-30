# search/

## Overview
Skill search module.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Skill search module. | — |
| config/synonyms.yaml | Config | Single source of truth for English/Chinese synonyms and typo corrections. | — |
| config_loader.py | Config | Loads `config/synonyms.yaml`; a missing file yields empty mappings with a warning. | ✅ |
| engine.py | Core | BM25 + regex skill search over available, model-invocable skills; all MCP skills index every tool name and the first sentence of the tool description; supports `select:name` exact lookup and `+term` required-term filters (a term must occur in the indexed document as typed, so `+get_issue` finds the tool `get_issue`); skill names, tool names and queries share one identifier rule (`_split_identifier`: the `snake_case` or `camelCase` identifier is kept as typed and its words are appended); `search_regex` reads the same index document as BM25; the relevance floor of a catalog of one to three skills is lowered to what such a catalog can score (`_small_catalog_floor`); QueryExpander on by default. | ✅ |
| query_expansion.py | Core | Adds query variants (typo-corrected, synonyms) without rewriting the caller's text; queries already in the "concept/translation/synonym" `/` format skip synonym expansion. | ✅ |
| synonym_expander.py | Core | Synonym expansion with whole-word English matching; mappings come only from `config/synonyms.yaml`. | ✅ |
| types.py | Config | Provides SkillSearchResult. | ✅ |
| typo_corrector.py | Core | Case-insensitive typo corrections loaded from `config/synonyms.yaml`. | ✅ |

## Key Dependencies

- `backends`
- `toolkits`
