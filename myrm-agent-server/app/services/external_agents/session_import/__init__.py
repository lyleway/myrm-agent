"""The conversations external agents saved on this machine: list them, bring one into a chat.

[INPUT]
- 无（门面；实现在同包的 agents / listing / importer / holding / render / gate / errors 模块）

[OUTPUT]
- importable_agents, importable_agent, ImportableAgent: the agents whose saved conversations can be read
- list_agent_sessions, SessionListing, ListedSession: a page of an agent's saved conversations and where each already lives
- import_agent_session, ImportedSession: bring one conversation into a chat
- SessionImportError, SessionImportFailure: every refusal a client tells apart
- import_unavailable, Unavailable: why a connection may not use any of this

[POS]
外部 Agent 本机会话导入的业务层（服务端）。读取与分页由 harness 的会话来源负责，这里决定哪些 Agent 可读、
会话已经落在哪个聊天或看板任务里、导入时怎样写成聊天。外部只从本门面导入。
"""

from app.services.external_agents.session_import.agents import ImportableAgent, importable_agent, importable_agents
from app.services.external_agents.session_import.errors import SessionImportError, SessionImportFailure
from app.services.external_agents.session_import.gate import Unavailable, import_unavailable
from app.services.external_agents.session_import.importer import ImportedSession, import_agent_session
from app.services.external_agents.session_import.listing import ListedSession, SessionListing, list_agent_sessions

__all__ = [
    "ImportableAgent",
    "ImportedSession",
    "ListedSession",
    "SessionImportError",
    "SessionImportFailure",
    "SessionListing",
    "Unavailable",
    "import_agent_session",
    "import_unavailable",
    "importable_agent",
    "importable_agents",
    "list_agent_sessions",
]
