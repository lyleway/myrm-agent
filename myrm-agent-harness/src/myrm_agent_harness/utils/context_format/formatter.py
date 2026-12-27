"""文档列表格式化

[INPUT]
- langchain_core.documents::Document (POS: LangChain 文档类型)
- core.context_vars::SourceIndexer (POS: 运行级来源编号函数的类型)
- utils.text_utils::PLANNING_ENCODING (POS: Token 计算与截断)
- utils.context_format.collection::collect_and_deduplicate_urls (POS: 按 URL 去重收集文档，生成来源条目与标签)
- utils.context_format.budget::apply_token_truncation (POS: 单篇 token 上限截断)

[OUTPUT]
- format_documents_with_metadata(): 格式化文档列表为字符串（带元数据），可给每个文档设 token 上限

[POS]
上下文格式化的入口。收集、单篇截断、拼接三个阶段的编排，输出格式统一。
"""

from langchain_core.documents import Document

from myrm_agent_harness.core.context_vars import SourceIndexer
from myrm_agent_harness.utils.context_format.budget import apply_token_truncation
from myrm_agent_harness.utils.context_format.collection import collect_and_deduplicate_urls
from myrm_agent_harness.utils.text_utils import PLANNING_ENCODING


def format_documents_with_metadata(
    documents: list[Document],
    questions: list[str] | None = None,
    include_title: bool = True,
    include_date: bool = True,
    extract_clean_content: bool = True,
    max_content_tokens: int | None = None,
    token_encoding: str = PLANNING_ENCODING,
    index_for: SourceIndexer | None = None,
) -> tuple[list[dict[str, object]], str]:
    """格式化文档列表，返回结构化元数据和上下文字符串

    纯粹的格式化功能，不包含引用逻辑。max_content_tokens 给每个文档的内容设上限，优先在句子边界截断；
    不加截断标记、不丢文档（搜索结果是摘录，每条都带网址）。为 None 时不截断。

    Args:
        documents: 文档列表
        questions: 查询关键词列表，会在上下文开头添加前缀
        include_title: 是否在头部包含标题
        include_date: 是否在头部包含日期
        extract_clean_content: 是否提取干净的内容（去除Front Matter但保留section）
        max_content_tokens: 单文档内容最大token数
        token_encoding: tiktoken编码器名称
        index_for: 来源编号函数（运行内同一来源编号不变），其结果写进每个来源的标签；
            None 时每次调用都从 1 开始按出现顺序编号

    Returns:
        元组：(结构化元数据列表, 格式化的上下文字符串)
        元数据格式: [{"url": "...", "title": "...", "snippet": "...", "date": "..."}, ...]
    """
    if not documents:
        return [], ""

    # 阶段 1：收集并去重 URL
    collection = collect_and_deduplicate_urls(documents, include_title, include_date, extract_clean_content, index_for)

    # 阶段 2：按单篇上限截断内容
    url_final_content = apply_token_truncation(collection, max_content_tokens, token_encoding)

    # 阶段 3：最终拼接
    formatted_parts = [
        f"{collection.url_to_header[url]}\n\n{url_final_content[url]}\n\n" for url in collection.url_to_header
    ]
    formatted_text = "".join(formatted_parts).strip()

    if questions:
        keywords_str = ", ".join(questions)
        formatted_text = f"relevant results for keywords [{keywords_str}]:\n{formatted_text}"

    return collection.sources_metadata, formatted_text
