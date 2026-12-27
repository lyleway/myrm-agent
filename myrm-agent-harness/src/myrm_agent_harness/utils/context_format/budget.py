"""Token 预算控制

[INPUT]
- utils.text_utils::truncate_by_tokens_with_boundary (POS: Token 计算与截断)
- utils.context_format.collection::DocumentCollection (POS: 文档集合的中间状态)

[OUTPUT]
- apply_token_truncation(): 给每个文档的内容设 token 上限，优先在句子边界截断

[POS]
上下文格式化的 token 预算阶段。只有单篇上限：每个文档独立封顶，不丢文档、不加截断标记。
"""

from myrm_agent_harness.utils.context_format.collection import DocumentCollection
from myrm_agent_harness.utils.text_utils import truncate_by_tokens_with_boundary


def apply_token_truncation(
    collection: DocumentCollection,
    max_content_tokens: int | None,
    token_encoding: str,
) -> dict[str, str]:
    """把每个文档的内容截断到 max_content_tokens 以内

    超限时优先在句子边界截断（边界须落在截断文本的后 20% 内，否则按 token 数硬截）。
    max_content_tokens 为 None 时只拼接、不截断。

    Args:
        collection: 文档集合
        max_content_tokens: 单文档内容 token 上限
        token_encoding: tiktoken编码器名称

    Returns:
        URL 到最终内容的映射，顺序与文档集合一致
    """
    url_final_content: dict[str, str] = {}
    for url in collection.url_to_header:
        content = "\n\n".join(collection.url_to_contents[url])
        if max_content_tokens is not None:
            content = truncate_by_tokens_with_boundary(content, max_content_tokens, token_encoding)
        url_final_content[url] = content
    return url_final_content
