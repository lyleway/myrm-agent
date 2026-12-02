"""The words of the benchmark's API surface: ten servers, sixty resources, fourteen actions, in two languages.

[INPUT]
- (none)

[OUTPUT]
- Resource, Action: one resource with its plural and Chinese name; one action with its descriptions, queries and HTTP shape
- SERVERS: server name -> (name style of its tools, its six resources)
- ACTIONS: action name -> Action

[POS]
Data only. A tool is a (resource, action) pair, so the surface has 60 x 14 = 840 tools; the catalog builders decide which
of them a benchmark uses. Descriptions and queries are written apart on purpose: a query paraphrases what a person would
type, so a search that only works on the description's own words does not score by luck.
"""

from __future__ import annotations

from typing import Literal, NamedTuple

type Style = Literal["snake", "camel"]


class Resource(NamedTuple):
    singular: str
    plural: str
    zh: str


class Action(NamedTuple):
    description: str
    query: str
    zh_query: str
    zh_verb: str
    method: str
    path_suffix: str


def _resources(*rows: tuple[str, str, str]) -> tuple[Resource, ...]:
    return tuple(Resource(*row) for row in rows)


SERVERS: dict[str, tuple[Style, tuple[Resource, ...]]] = {
    "code-hosting": (
        "snake",
        _resources(
            ("repository", "repositories", "代码仓库"),
            ("branch", "branches", "分支"),
            ("commit", "commits", "提交记录"),
            ("pull request", "pull requests", "合并请求"),
            ("issue", "issues", "议题"),
            ("release", "releases", "发布版本"),
        ),
    ),
    "billing": (
        "camel",
        _resources(
            ("invoice", "invoices", "发票"),
            ("customer", "customers", "客户"),
            ("subscription", "subscriptions", "订阅"),
            ("payment", "payments", "付款记录"),
            ("refund", "refunds", "退款单"),
            ("coupon", "coupons", "优惠券"),
        ),
    ),
    "helpdesk": (
        "snake",
        _resources(
            ("ticket", "tickets", "工单"),
            ("agent", "agents", "客服人员"),
            ("macro", "macros", "快捷回复"),
            ("survey", "surveys", "满意度调查"),
            ("article", "articles", "帮助文章"),
            ("queue", "queues", "工单队列"),
        ),
    ),
    "calendar": (
        "camel",
        _resources(
            ("event", "events", "日程"),
            ("calendar", "calendars", "日历"),
            ("reminder", "reminders", "提醒"),
            ("attendee", "attendees", "参会人"),
            ("room", "rooms", "会议室"),
            ("booking", "bookings", "预约"),
        ),
    ),
    "drive": (
        "snake",
        _resources(
            ("file", "files", "文件"),
            ("folder", "folders", "文件夹"),
            ("share link", "share links", "共享链接"),
            ("revision", "revisions", "历史版本"),
            ("label", "labels", "标签"),
            ("quota", "quotas", "存储配额"),
        ),
    ),
    "people": (
        "camel",
        _resources(
            ("employee", "employees", "员工"),
            ("department", "departments", "部门"),
            ("leave request", "leave requests", "请假单"),
            ("contract", "contracts", "合同"),
            ("payslip", "payslips", "工资条"),
            ("candidate", "candidates", "候选人"),
        ),
    ),
    "shop": (
        "snake",
        _resources(
            ("order", "orders", "订单"),
            ("product", "products", "商品"),
            ("cart", "carts", "购物车"),
            ("shipment", "shipments", "物流单"),
            ("review", "reviews", "商品评价"),
            ("warehouse", "warehouses", "仓库"),
        ),
    ),
    "insights": (
        "camel",
        _resources(
            ("report", "reports", "报表"),
            ("dashboard", "dashboards", "数据看板"),
            ("metric", "metrics", "指标"),
            ("segment", "segments", "用户分群"),
            ("funnel", "funnels", "转化漏斗"),
            ("alert rule", "alert rules", "告警规则"),
        ),
    ),
    "chat": (
        "snake",
        _resources(
            ("channel", "channels", "频道"),
            ("message", "messages", "消息"),
            ("thread", "threads", "会话串"),
            ("mention", "mentions", "提及"),
            ("webhook", "webhooks", "回调地址"),
            ("message template", "message templates", "消息模板"),
        ),
    ),
    "cloud-ops": (
        "camel",
        _resources(
            ("server", "servers", "服务器"),
            ("deployment", "deployments", "部署"),
            ("cluster", "clusters", "集群"),
            ("secret", "secrets", "密钥"),
            ("domain", "domains", "域名"),
            ("backup", "backups", "备份"),
        ),
    ),
}

ACTIONS: dict[str, Action] = {
    "list": Action(
        "List {plural} with optional filters and pagination.",
        "show me all the {plural}",
        "列出所有{zh}",
        "列出",
        "GET",
        "",
    ),
    "get": Action(
        "Get one {singular} by its identifier.",
        "look up a single {singular} and show its details",
        "查看某个{zh}的详情",
        "查看",
        "GET",
        "/{id}",
    ),
    "create": Action(
        "Create a new {singular} from the given fields.",
        "I need to make a new {singular}",
        "新建一个{zh}",
        "新建",
        "POST",
        "",
    ),
    "update": Action(
        "Update fields of an existing {singular}.",
        "change the details of an existing {singular}",
        "修改已有的{zh}",
        "修改",
        "PATCH",
        "/{id}",
    ),
    "delete": Action(
        "Delete a {singular} permanently.", "remove a {singular} for good", "彻底删除{zh}", "删除", "DELETE", "/{id}"
    ),
    "search": Action(
        "Search {plural} by free text and filters.",
        "find {plural} that match some words",
        "按关键词搜索{zh}",
        "搜索",
        "POST",
        "/search",
    ),
    "archive": Action(
        "Archive a {singular} so it no longer appears in default views.",
        "put away an old {singular}",
        "归档旧的{zh}",
        "归档",
        "POST",
        "/{id}/archive",
    ),
    "restore": Action(
        "Restore an archived {singular}.",
        "bring back an archived {singular}",
        "恢复已归档的{zh}",
        "恢复",
        "POST",
        "/{id}/restore",
    ),
    "assign": Action(
        "Assign a {singular} to a user or team.",
        "hand a {singular} over to someone",
        "把{zh}分配给某个人",
        "分配",
        "PUT",
        "/{id}/assignee",
    ),
    "close": Action(
        "Close a {singular} that is finished.",
        "mark a {singular} as finished",
        "关闭已完成的{zh}",
        "关闭",
        "POST",
        "/{id}/close",
    ),
    "reopen": Action(
        "Reopen a {singular} that was closed.",
        "open a closed {singular} again",
        "重新打开已关闭的{zh}",
        "重开",
        "POST",
        "/{id}/reopen",
    ),
    "export": Action(
        "Export {plural} to a spreadsheet.",
        "download {plural} as a file",
        "把{zh}导出成文件",
        "导出",
        "POST",
        "/export",
    ),
    "duplicate": Action(
        "Duplicate a {singular} with its settings.",
        "make a copy of a {singular}",
        "复制一个{zh}",
        "复制",
        "POST",
        "/{id}/duplicate",
    ),
    "subscribe": Action(
        "Subscribe the caller to changes of a {singular}.",
        "notify me when a {singular} changes",
        "订阅{zh}的变更通知",
        "订阅",
        "PUT",
        "/{id}/subscription",
    ),
}

PLURAL_ACTIONS = frozenset({"list", "search", "export"})
"""Actions whose tool name uses the plural of the resource."""
