"""LLM-Wiki Knowledge Base Toolkit (Karpathy Architecture).

A framework-level toolkit for building self-evolving knowledge bases.
LLM acts as a "compiler" to maintain structured markdown wikis.


[INPUT]
- wiki.core::WikiStructure, WikiConfig (POS: wiki file system abstraction and configuration)
- wiki.pipeline.compiler::WikiCompiler (POS: LLM-powered wiki compilation engine)
- wiki.retrieval.query::WikiQueryEngine (POS: wiki query and enhancement engine)
- wiki.maintenance.linter::WikiLinter (POS: wiki health check and maintenance)
- wiki.wiki_agent_tools::create_wiki_tools (POS: LangChain tool integration layer for Wiki toolkit.)
- wiki.source_loader::fetch_url_markdown, SourceLoadError (POS: readable markdown of a URL for ingestion)

[OUTPUT]
- WikiStructure: file system abstraction for wiki
- WikiCompiler: LLM-powered compilation engine
- WikiQueryEngine: query and enhance knowledge base
- WikiLinter: health checks and maintenance
- WikiConfig: wiki configuration
- create_wiki_tools: LangChain agent tool factory (ingest, query, apply)
- fetch_url_markdown, SourceLoadError: read a URL for ingestion; a page with nothing readable raises SourceLoadError

[POS]
Wiki toolkit entry point. Provides a self-evolving knowledge base framework using LLM
as a "compiler" for structured markdown wikis with ingest/query agent tools plus REST-only compile/maintain.

## Architecture

4-stage cycle:
1. **Ingest**: Raw documents (PDFs, markdown, web) → raw/
2. **Compile**: LLM extracts concepts → generates wiki articles
3. **Query & Enhance**: Answer questions → archive valuable results
4. **Lint & Maintain**: Health checks → auto-repair → discover connections

## Core Components

- WikiStructure: File system abstraction
- WikiCompiler: LLM-powered compilation engine
- WikiQueryEngine: Query and enhance knowledge base
- WikiLinter: Health checks and maintenance
- Wiki Tools: LangChain agent tools (ingest, query, apply); admin compile/maintain via REST

## Quick Start

```python
from langchain_openai import ChatOpenAI
from myrm_agent_harness.toolkits.wiki import (
    WikiStructure,
    WikiCompiler,
    WikiQueryEngine,
    WikiLinter,
    WikiConfig,
    create_wiki_tools,
)

# Setup
llm = ChatOpenAI(model="gpt-4")
structure = WikiStructure(base_dir="./my-wiki")
config = WikiConfig()

# Initialize components
compiler = WikiCompiler(llm, structure, config)
# Retrieval uses the built-in FTS5 index (BM25-ranked, published pages only, hybrid with vectors).
query_engine = WikiQueryEngine(llm, structure, config)

# Create tools for Agent
tools = create_wiki_tools(compiler, query_engine, structure)

# Now Agent can use: wiki_ingest, wiki_query, wiki_apply
```

## Design Principles

- **Framework-level**: Zero dependencies on business logic
- **Multi-tenant ready**: Each user gets isolated wiki (via base_dir)
- **Configurable**: WikiConfig for all behavior switches
- **Observable**: EventLog integration for statistics
- **Parallel-optimized**: 10x faster compilation with concurrency
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.wiki.core.config import (
        WikiCompileConfig,
        WikiConfig,
        WikiQueryConfig,
        WikiQueryMode,
    )
    from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
    from myrm_agent_harness.toolkits.wiki.core.types import (
        CompileResult,
        ConceptInfo,
        LintIssue,
        LintResult,
        QueryResult,
        WikiArticle,
        WikiMetadata,
    )
    from myrm_agent_harness.toolkits.wiki.maintenance.linter import WikiLinter
    from myrm_agent_harness.toolkits.wiki.mcp_server import register_wiki_mcp_tools
    from myrm_agent_harness.toolkits.wiki.pipeline.compiler import WikiCompiler
    from myrm_agent_harness.toolkits.wiki.pipeline.pending import WikiPendingEditsManager
    from myrm_agent_harness.toolkits.wiki.pipeline.queue import WikiIngestionQueue
    from myrm_agent_harness.toolkits.wiki.retrieval.query import WikiQueryEngine
    from myrm_agent_harness.toolkits.wiki.source_loader import SourceLoadError, fetch_url_markdown
    from myrm_agent_harness.toolkits.wiki.wiki_agent_tools import create_wiki_agent_tools, create_wiki_tools

_EXPORTS: dict[str, tuple[str, str]] = {
    "CompileResult": ("myrm_agent_harness.toolkits.wiki.core.types", "CompileResult"),
    "ConceptInfo": ("myrm_agent_harness.toolkits.wiki.core.types", "ConceptInfo"),
    "LintIssue": ("myrm_agent_harness.toolkits.wiki.core.types", "LintIssue"),
    "LintResult": ("myrm_agent_harness.toolkits.wiki.core.types", "LintResult"),
    "QueryResult": ("myrm_agent_harness.toolkits.wiki.core.types", "QueryResult"),
    "SourceLoadError": ("myrm_agent_harness.toolkits.wiki.source_loader", "SourceLoadError"),
    "WikiArticle": ("myrm_agent_harness.toolkits.wiki.core.types", "WikiArticle"),
    "WikiCompileConfig": ("myrm_agent_harness.toolkits.wiki.core.config", "WikiCompileConfig"),
    "WikiCompiler": ("myrm_agent_harness.toolkits.wiki.pipeline.compiler", "WikiCompiler"),
    "WikiConfig": ("myrm_agent_harness.toolkits.wiki.core.config", "WikiConfig"),
    "WikiIngestionQueue": ("myrm_agent_harness.toolkits.wiki.pipeline.queue", "WikiIngestionQueue"),
    "WikiLinter": ("myrm_agent_harness.toolkits.wiki.maintenance.linter", "WikiLinter"),
    "WikiMetadata": ("myrm_agent_harness.toolkits.wiki.core.types", "WikiMetadata"),
    "WikiPendingEditsManager": ("myrm_agent_harness.toolkits.wiki.pipeline.pending", "WikiPendingEditsManager"),
    "WikiQueryConfig": ("myrm_agent_harness.toolkits.wiki.core.config", "WikiQueryConfig"),
    "WikiQueryEngine": ("myrm_agent_harness.toolkits.wiki.retrieval.query", "WikiQueryEngine"),
    "WikiQueryMode": ("myrm_agent_harness.toolkits.wiki.core.config", "WikiQueryMode"),
    "WikiStructure": ("myrm_agent_harness.toolkits.wiki.core.structure", "WikiStructure"),
    "create_wiki_agent_tools": ("myrm_agent_harness.toolkits.wiki.wiki_agent_tools", "create_wiki_agent_tools"),
    "create_wiki_tools": ("myrm_agent_harness.toolkits.wiki.wiki_agent_tools", "create_wiki_tools"),
    "fetch_url_markdown": ("myrm_agent_harness.toolkits.wiki.source_loader", "fetch_url_markdown"),
    "register_wiki_mcp_tools": ("myrm_agent_harness.toolkits.wiki.mcp_server", "register_wiki_mcp_tools"),
}

__all__ = [
    "CompileResult",
    "ConceptInfo",
    "LintIssue",
    "LintResult",
    "QueryResult",
    "SourceLoadError",
    "WikiArticle",
    "WikiCompileConfig",
    "WikiCompiler",
    "WikiConfig",
    "WikiIngestionQueue",
    "WikiLinter",
    "WikiMetadata",
    "WikiPendingEditsManager",
    "WikiQueryConfig",
    "WikiQueryEngine",
    "WikiQueryMode",
    "WikiStructure",
    "create_wiki_agent_tools",
    "create_wiki_tools",
    "fetch_url_markdown",
    "register_wiki_mcp_tools",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
