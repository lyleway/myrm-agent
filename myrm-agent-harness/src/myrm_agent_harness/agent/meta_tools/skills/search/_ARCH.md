# search/

## Overview
Skill search module.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Skill search module. | — |
| config/synonyms.yaml | Config | Single source of truth for the search vocabulary: `english` (term to alternatives), `chinese` (a few hundred terms of two or more characters; the first synonym without a Chinese character is the term's translation), `generic` (everyday verbs and nouns such as search, upload, status: they give single-term variants but never enter the translated query, since nearly every description holds them) and `typos`. | — |
| config_loader.py | Config | Loads the four sections of `config/synonyms.yaml` into the typed `SearchConfig`; an entry that is not a list of texts is logged and left out, a missing or unreadable file yields empty sections with a warning; parsed with libyaml when the PyYAML build has it (3 ms against 28 ms, paid by every engine that is built). | ✅ |
| engine.py | Core | BM25 + regex skill search over available, model-invocable skills; all MCP skills index every tool name and the first sentence of the tool description; supports `select:name` exact lookup and `+term` required-term filters (a term must occur in the indexed document as typed, so `+get_issue` finds the tool `get_issue`); skill names, tool names and queries share one identifier rule (`_split_identifier`: the `snake_case` or `camelCase` identifier is kept as typed and its words are appended); `search_regex` reads the same index document as BM25; the relevance floor of a catalog of one to three skills is lowered to what such a catalog can score (`_small_catalog_floor`); QueryExpander on by default. | ✅ |
| query_expansion.py | Core | Adds query variants (typo-corrected, translated, synonyms) without rewriting the caller's text, at most `MAX_VARIANTS` (5) in all; queries already in the "concept/translation/synonym" `/` format skip synonym expansion. | ✅ |
| synonym_expander.py | Core | Synonym expansion with whole-word English matching; `bridge()` replaces every Chinese lexicon term of a query at once (longest term wins) by its translation plus the plural forms of the translation's words, since the index has no stemming, and `expand()` puts that bridged query right after the original; mappings come only from `config/synonyms.yaml`. | ✅ |
| types.py | Config | Provides SkillSearchResult. | ✅ |
| typo_corrector.py | Core | Case-insensitive typo corrections loaded from `config/synonyms.yaml`. | ✅ |

## Key Dependencies

- `backends`
- `toolkits`
