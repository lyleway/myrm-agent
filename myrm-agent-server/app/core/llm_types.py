"""Type-only facade for LLM model types used in FastAPI dependency annotations.

FastAPI resolves string annotations when it registers routes. Importing the real LangChain
classes there would load the model runtime on every server start, so the runtime value is a
plain placeholder while type checkers still see the concrete ``BaseChatModel`` type.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from langchain_core.language_models.chat_models import BaseChatModel
else:
    BaseChatModel = object

__all__ = ["BaseChatModel"]
