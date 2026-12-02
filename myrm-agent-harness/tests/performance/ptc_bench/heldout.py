"""A second catalog for search, shaped differently from the benchmark surface: eleven familiar kinds of MCP server.

[INPUT]
- .catalog::Query (POS: a query text with its kind and the tool and server it is about)
- backends.skills.types::MCPSkillData, SkillMetadata (POS: the skill an MCP server becomes)

[OUTPUT]
- heldout_skills(): the eleven servers as the skills the generator writes
- HELDOUT_QUERIES: sixty-five Chinese requests, each naming the tool and the server that holds it
- HELDOUT_NEGATIVES: ten requests that no server of the catalog serves

[POS]
The benchmark surface and the synonym lexicon are written by the same hand, so recall measured on that surface alone
would overstate how well the lexicon serves servers it was not written for. This catalog is made of tool names and
English descriptions the way real servers write them (verbs and nouns of their own, a description of one sentence),
and its requests are the Chinese a person types without naming the product. It is the check on the surface the
lexicon was not tuned to, and its numbers are read next to the benchmark's, never instead of them.
"""

from __future__ import annotations

from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from tests.performance.ptc_bench.catalog import Query

type _Tool = tuple[str, str]  # name, description
type _Request = tuple[str, str]  # text, the tool it is about
type _Server = tuple[str, tuple[_Tool, ...], tuple[_Request, ...]]

_SERVERS: dict[str, _Server] = {
    "github": (
        "Work with code repositories, branches, pull requests and issues.",
        (
            ("create_issue", "Open a new issue in a repository."),
            ("list_pull_requests", "List the pull requests of a repository."),
            ("merge_pull_request", "Merge a pull request into its base branch."),
            ("search_code", "Search the code of repositories for a string."),
            ("create_branch", "Create a branch from a commit."),
            ("get_file_contents", "Read a file or directory of a repository."),
        ),
        (
            ("帮我提一个新的缺陷单到代码仓库", "create_issue"),
            ("列出所有待审核的合并请求", "list_pull_requests"),
            ("合并这个拉取请求", "merge_pull_request"),
            ("在仓库里搜索某个函数的代码", "search_code"),
            ("新建一个开发分支", "create_branch"),
            ("读取仓库里README文件的内容", "get_file_contents"),
        ),
    ),
    "slack": (
        "Read and post messages in team chat channels.",
        (
            ("send_message", "Post a message to a channel."),
            ("list_channels", "List the channels of the workspace."),
            ("get_channel_history", "Read the recent messages of a channel."),
            ("add_reaction", "Add an emoji reaction to a message."),
            ("upload_file", "Share a file in a channel."),
            ("set_status", "Set the status of the signed-in user."),
        ),
        (
            ("给团队频道发一条消息", "send_message"),
            ("列出工作区所有的频道", "list_channels"),
            ("看看频道里最近的聊天记录", "get_channel_history"),
            ("给这条消息加一个表情回应", "add_reaction"),
            ("把文件上传到频道里", "upload_file"),
            ("设置我的状态为忙碌", "set_status"),
        ),
    ),
    "notion": (
        "Create and edit pages and databases in a shared workspace.",
        (
            ("create_page", "Create a page under a parent page or database."),
            ("query_database", "Query the rows of a database with a filter."),
            ("append_block_children", "Append content blocks to the end of a page."),
            ("search", "Search pages and databases by title."),
            ("update_page", "Change the properties of a page."),
            ("retrieve_comments", "Read the comments of a page."),
        ),
        (
            ("新建一个笔记页面", "create_page"),
            ("查询数据库里的记录", "query_database"),
            ("往页面末尾追加一段内容", "append_block_children"),
            ("搜索知识库里的文档", "search"),
            ("更新页面的标题", "update_page"),
            ("查看页面上的评论", "retrieve_comments"),
        ),
    ),
    "stripe": (
        "Take payments and manage customers, invoices and subscriptions.",
        (
            ("create_payment_link", "Create a link a customer can pay through."),
            ("list_customers", "List the customers of the account."),
            ("create_refund", "Refund a payment in full or in part."),
            ("retrieve_balance", "Read the balance of the account."),
            ("list_invoices", "List the invoices of a customer."),
            ("create_subscription", "Start a recurring subscription for a customer."),
        ),
        (
            ("生成一个收款链接", "create_payment_link"),
            ("列出所有客户", "list_customers"),
            ("给这笔付款办理退款", "create_refund"),
            ("查询账户余额", "retrieve_balance"),
            ("查看最近的账单", "list_invoices"),
            ("为客户开通订阅", "create_subscription"),
        ),
    ),
    "gmail": (
        "Send, search and organize email.",
        (
            ("send_email", "Send an email message."),
            ("search_messages", "Search the mailbox with a query."),
            ("read_thread", "Read all messages of a conversation."),
            ("create_draft", "Save a message as a draft."),
            ("add_label", "Put a label on a message."),
            ("list_labels", "List the labels of the mailbox."),
        ),
        (
            ("发一封邮件给客户", "send_email"),
            ("搜索收件箱里的邮件", "search_messages"),
            ("读取这个邮件会话的全部内容", "read_thread"),
            ("起草一封邮件先存着", "create_draft"),
            ("给这封邮件打上标签", "add_label"),
            ("列出所有的邮件标签", "list_labels"),
        ),
    ),
    "drive": (
        "Find, read and share files and folders in cloud storage.",
        (
            ("search_files", "Search files by name or content."),
            ("read_file", "Read the content of a file."),
            ("create_folder", "Create a folder."),
            ("share_file", "Give another person access to a file."),
            ("move_file", "Move a file to another folder."),
            ("delete_file", "Move a file to the trash."),
        ),
        (
            ("在云盘里搜索文件", "search_files"),
            ("读取这个文档的内容", "read_file"),
            ("新建一个文件夹", "create_folder"),
            ("把文件分享给同事", "share_file"),
            ("把文件移动到另一个文件夹", "move_file"),
            ("删除云盘里的这个文件", "delete_file"),
        ),
    ),
    "postgres": (
        "Run read-only SQL against a PostgreSQL database and inspect its schema.",
        (
            ("query", "Run a read-only SQL query."),
            ("list_tables", "List the tables of a schema."),
            ("describe_table", "Show the columns and types of a table."),
            ("insert_rows", "Insert rows into a table."),
            ("explain_query", "Show the execution plan of a query."),
        ),
        (
            ("查询用户表里的数据", "query"),
            ("列出所有的数据表", "list_tables"),
            ("查看这张表的结构", "describe_table"),
            ("往表里插入几行数据", "insert_rows"),
            ("分析这条语句的执行计划", "explain_query"),
        ),
    ),
    "calendar": (
        "Schedule and manage calendar events and meetings.",
        (
            ("create_event", "Create an event on a calendar."),
            ("list_events", "List the events in a time range."),
            ("update_event", "Change the time or details of an event."),
            ("delete_event", "Cancel an event."),
            ("find_free_time", "Find a slot when all attendees are free."),
            ("list_calendars", "List the calendars of the user."),
        ),
        (
            ("创建一个日程", "create_event"),
            ("查看下周的日程安排", "list_events"),
            ("修改会议的时间", "update_event"),
            ("取消这个日程", "delete_event"),
            ("找一个大家都有空的时间", "find_free_time"),
            ("列出我的所有日历", "list_calendars"),
        ),
    ),
    "sentry": (
        "Track application errors and crashes in production.",
        (
            ("list_issues", "List the error groups of a project."),
            ("get_issue_details", "Read the stack trace and events of an error group."),
            ("resolve_issue", "Mark an error group as resolved."),
            ("list_projects", "List the monitored projects."),
            ("search_events", "Search the recent error events."),
            ("assign_issue", "Assign an error group to a team member."),
        ),
        (
            ("查看线上报错列表", "list_issues"),
            ("看这个错误的详细信息和堆栈", "get_issue_details"),
            ("把这个问题标记为已解决", "resolve_issue"),
            ("列出被监控的项目", "list_projects"),
            ("搜索最近的异常事件", "search_events"),
            ("把这个问题指派给同事", "assign_issue"),
        ),
    ),
    "shop": (
        "Manage the orders, products, stock and discounts of an online store.",
        (
            ("list_orders", "List the orders of the store."),
            ("get_product", "Read the details of a product."),
            ("update_inventory", "Set the stock level of a product."),
            ("create_discount", "Create a discount code."),
            ("fulfill_order", "Mark an order as shipped."),
            ("list_customers", "List the customers of the store."),
        ),
        (
            ("查看最近的订单", "list_orders"),
            ("获取商品的详细信息", "get_product"),
            ("更新商品的库存数量", "update_inventory"),
            ("创建一个折扣码", "create_discount"),
            ("给这个订单安排发货", "fulfill_order"),
            ("列出店铺的所有客户", "list_customers"),
        ),
    ),
    "tracker": (
        "Plan work: tasks, projects, sprints and comments.",
        (
            ("create_task", "Create a task in a project."),
            ("update_task", "Change the status or assignee of a task."),
            ("list_projects", "List the projects of the team."),
            ("get_current_sprint", "Read the active sprint with its tasks."),
            ("add_comment", "Comment on a task."),
            ("search_tasks", "Search tasks by text."),
        ),
        (
            ("创建一个需求任务", "create_task"),
            ("把任务的状态改为进行中", "update_task"),
            ("列出团队所有的项目", "list_projects"),
            ("查看当前的迭代", "get_current_sprint"),
            ("给任务添加一条评论", "add_comment"),
            ("搜索相关的任务", "search_tasks"),
        ),
    ),
}


def _skill(server: str, description: str, tools: tuple[_Tool, ...]) -> SkillMetadata:
    schemas: dict[str, dict[str, object]] = {
        name: {"description": text, "inputSchema": {"type": "object", "properties": {}}} for name, text in tools
    }
    mcp = MCPSkillData(server=server, tools=[name for name, _ in tools], config=[], tool_schemas=schemas)
    return SkillMetadata(name=f"mcp_{server}_skill", description=description, mcp=mcp)


def heldout_skills() -> list[SkillMetadata]:
    return [_skill(server, description, tools) for server, (description, tools, _) in _SERVERS.items()]


HELDOUT_QUERIES: tuple[Query, ...] = tuple(
    Query(text, "zh", tool, server, "snake") for server, (_, _, requests) in _SERVERS.items() for text, tool in requests
)

# Requests no server of the catalog serves: whatever search returns for them is a false hit.
HELDOUT_NEGATIVES: tuple[str, ...] = (
    "查询北京明天的天气",
    "把这段话翻译成英文",
    "播放一首轻音乐",
    "帮我订一张去上海的机票",
    "生成一张风景图片",
    "控制客厅的智能灯",
    "识别这张照片里的文字",
    "计算一下房贷的月供",
    "帮我写一首关于春天的诗",
    "给我讲个笑话",
)
