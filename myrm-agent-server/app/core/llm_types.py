"""Type-only facade for LLM model types used in FastAPI dependency annotations.

[INPUT]
- langchain_core.language_models.chat_models::BaseChatModel (POS: real LangChain chat-model base type for type checkers)

[OUTPUT]
- BaseChatModel: runtime placeholder object; TYPE_CHECKING uses the concrete LangChain class

[POS]
Type-only facade. FastAPI resolves string annotations when it registers routes; importing the real LangChain class
there would load the model runtime on every server start, so the runtime value is a plain placeholder while type
checkers still see the concrete ``BaseChatModel`` type.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from langchain_core.language_models.chat_models import BaseChatModel
else:
    BaseChatModel = object

__all__ = ["BaseChatModel"]
