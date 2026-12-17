"""LLM 流式输出文本清洗

[INPUT]
- re::re (POS: Python 正则表达式库)
- core.events::THINKING_TAG_NAMES (POS: canonical thinking tag name set)

[OUTPUT]
- sanitize_llm_output(): 移除 LLM 推理标签、工具协议标签、控制 token 和无效 Unicode
- sanitize_text(): sanitize_llm_output 的通用名（仅限模型输出）
- MODEL_TOKEN_PATTERN: 模型控制 token（``<|…|>`` 与全角 ``<｜…｜>``）的唯一定义，清洗与调用方的泄漏判断共用
- strip_control_chars(): 仅移除控制字符 / 控制 token / 无效 Unicode（第 4 层），保留全部标记，用于不可信的用户原文；``keep_model_tokens`` 保留控制 token，交给调用方自己判断
- encodable_text(): 只把孤立代理项换成 U+FFFD、其余原样保留，使文本可被 UTF-8 编码；本来就可编码的文本原对象返回
- extract_and_strip_think_blocks(): 静态提取 reasoning 内容并剥离原文本标签，用于历史记录提纯与 LLM 响应答案提取（chat_utils.extract_answer_text 复用）；同样支持 ``keep_model_tokens``

[POS]
LLM streaming output sanitizer. Four-layer filtering ensures clean, garble-free text for user display;
layer 4 alone is exposed for user-authored text, where tags are content rather than protocol leakage.
``encodable_text`` is the repair for text that only has to become encodable (a wire body, a JSON response, a database bind)
and must not lose anything else.

"""

from __future__ import annotations

import re
from functools import lru_cache

from myrm_agent_harness.core.events import THINKING_TAG_NAMES

_REASONING_TAG_NAMES = "|".join(THINKING_TAG_NAMES)
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")
_REPLACEMENT = "\ufffd"

# Chat-template tokens a model prints when its endpoint does not hide them: ``<|im_end|>`` and the full-width
# ``<｜end▁of▁sentence｜>`` of DeepSeek.
MODEL_TOKEN_PATTERN = re.compile(r"<[|\uFF5C][^|\uFF5C>]+[|\uFF5C]>")


@lru_cache(maxsize=1)
def _think_block_re() -> re.Pattern[str]:
    """Matches paired reasoning tags and their content (non-greedy). Group 1 captures the inner reasoning text."""
    return re.compile(
        rf"<(?:{_REASONING_TAG_NAMES})(?:\s[^>]*)?>(.*?)</(?:{_REASONING_TAG_NAMES})>",
        re.DOTALL | re.IGNORECASE,
    )


@lru_cache(maxsize=1)
def _think_orphan_re() -> re.Pattern[str]:
    """Matches orphaned (unpaired) reasoning open/close tags."""
    return re.compile(
        rf"</?(?:{_REASONING_TAG_NAMES})\b[^>]*>",
        re.IGNORECASE,
    )


@lru_cache(maxsize=1)
def _tool_protocol_tag_re() -> re.Pattern[str]:
    """Matches leaked tool-call protocol tags (open, close, self-closing).

    LLMs occasionally emit internal XML protocol fragments (e.g. a trailing
    ``</parameter>`` after a tool dispatch, or a dangling ``<invoke>`` when
    the structured tool_use API path fails). These tags are never legitimate
    prose and must be stripped before user display.

    Covers Anthropic ``antml:``-namespaced variants observed in production.
    """
    return re.compile(
        r"</?(?:antml:)?(?:parameter|invoke|function_calls|tool_call|tool_result|tool_response|tool_use)\b[^>]*>",
        re.IGNORECASE,
    )


@lru_cache(maxsize=2)
def _compiled_sanitizer(keep_model_tokens: bool) -> re.Pattern[str]:
    """Compiled regex for control-character removal, and for model-token removal unless the tokens are kept."""
    patterns = [
        r"[\x00-\x08\x0B\x0C\x0E-\x1F]",
        r"[\x7F-\x9F]",
        r"\uFFFD",
        r"[\uD800-\uDFFF]",
    ]
    if not keep_model_tokens:
        patterns.append(MODEL_TOKEN_PATTERN.pattern)
    return re.compile("|".join(patterns))


def strip_control_chars(text: str, *, keep_model_tokens: bool = False) -> str:
    """Remove control characters and invalid Unicode, leaving all markup intact.

    This is layer 4 of ``sanitize_text`` on its own: C0/C1 control characters
    (tab, LF and CR are kept), model-specific tokens ``<|…|>`` and their
    full-width ``<｜…｜>`` variants, the replacement character ``\\uFFFD`` and
    unpaired surrogates. ``keep_model_tokens`` leaves the tokens in place for a
    caller that judges them itself: once removed, ``<|im_start|>assistant``
    reads as the plain word ``assistant``.

    Use it for untrusted *user-authored* text (chat input, forms, query
    strings), where ``<think>``, ``<function_calls>`` and similar tags are
    legitimate content. ``sanitize_text`` is for model output only: its tag
    layers would delete such content.

    Args:
        text: Raw text to clean.
        keep_model_tokens: Keep the model-specific tokens instead of removing them.

    Returns:
        The text without control characters (may be empty string).
    """
    if not text:
        return text
    return _compiled_sanitizer(keep_model_tokens).sub("", text)


def encodable_text(text: str) -> str:
    """*text* itself when UTF-8 can encode it, else a copy with each lone surrogate replaced by ``U+FFFD``.

    Python hands back a file name or output that was not valid UTF-8 as text holding lone surrogates (``os.fsdecode``
    maps an undecodable byte to ``U+DC80``..``U+DCFF``), and a YAML or JSON document can spell one as an escape.
    Such a string cannot be encoded for an HTTP body, a JSON response or a SQLite bind. Nothing else is touched, and
    an encodable text comes back as the same object, so a prompt prefix built from it stays byte-identical.
    """
    if text.isascii():
        return text
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return _LONE_SURROGATE.sub(_REPLACEMENT, text)
    return text


def extract_and_strip_think_blocks(text: str, *, keep_model_tokens: bool = False) -> tuple[str, str]:
    """Extract reasoning blocks from text and strip them from the original.

    This handles extracting ``<think>...</think>`` (and variants) into a combined
    reasoning string, while returning the remaining clean content.
    Control characters are also stripped.

    Args:
        text: Raw text to parse.
        keep_model_tokens: Keep the model-specific ``<|…|>`` tokens instead of removing them.

    Returns:
        A tuple of (clean_content, reasoning_content).
    """
    if not text:
        return "", ""

    reasoning_parts = []
    if "<" in text:
        for match in _think_block_re().finditer(text):
            reasoning_parts.append(match.group(1).strip())

        text = _think_block_re().sub("", text)
        text = _think_orphan_re().sub("", text)
        text = _tool_protocol_tag_re().sub("", text)

    clean_text = strip_control_chars(text, keep_model_tokens=keep_model_tokens).strip()
    reasoning_text = strip_control_chars("\n\n".join(reasoning_parts), keep_model_tokens=keep_model_tokens).strip()

    return clean_text, reasoning_text


def sanitize_text(text: str) -> str:
    """Remove reasoning tags, tool protocol tags, control tokens and invalid Unicode.

    Sanitizer for model output (and text derived from it). Layers 1-3 delete
    markup together with its content, which is right for leaked protocol
    fragments but destroys user-authored text that merely mentions such tags;
    use ``strip_control_chars`` for user input. Performs four-layer filtering:

    1. **Paired reasoning blocks** — ``<think>…</think>`` and variants
       (thinking, thought, antthinking, reasoning, REASONING_SCRATCHPAD)
       with their enclosed content.
    2. **Orphaned reasoning tags** — stray open/close tags left after
       step 1 (e.g. ``</think>`` without a matching ``<think>``).
    3. **Tool protocol tags** — leaked XML fragments from tool-call
       protocols (``<parameter>``, ``<invoke>``, ``<function_calls>``,
       ``<tool_call>``, ``<tool_result>``, ``antml:`` variants).
    4. **Control characters** — C0/C1 control chars, model-specific
       tokens ``<|…|>`` and full-width ``<｜…｜>`` variants,
       replacement char ``\\uFFFD``, unpaired surrogates.

    A fast-path check skips the tag regex when no ``<`` is present
    in *text* (the common case for most text).

    Args:
        text: Raw text to sanitize.

    Returns:
        Sanitized text (may be empty string).
    """
    if not text:
        return text
    if "<" in text:
        text = _think_block_re().sub("", text)
        text = _think_orphan_re().sub("", text)
        text = _tool_protocol_tag_re().sub("", text)
    return strip_control_chars(text)


def sanitize_llm_output(text: str) -> str:
    """Remove reasoning tags, tool protocol tags, control tokens and invalid Unicode from LLM output.

    Specialized alias for ``sanitize_text`` with semantic naming for
    LLM output context. Performs the same four-layer sanitization.

    This function is called automatically by the event pipeline on every
    streaming MESSAGE chunk before it reaches the user.

    Args:
        text: Raw text chunk from the LLM.

    Returns:
        Sanitized text (may be empty string).
    """
    return sanitize_text(text)
