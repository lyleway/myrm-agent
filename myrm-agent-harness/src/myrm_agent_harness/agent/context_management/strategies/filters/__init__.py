"""Filters module.

提供确定性的混合过滤策略（均不调用模型）：
- HeadTailFilter: 首尾预览过滤器（grep/glob 行列表、HTML/Markdown/纯文本，原样保留首尾行）
- StructuralFilter: 结构化数据过滤器（JSON/XML/代码/CSV/YAML/日志）

特性：
- 智能内容类型检测
- 动态读取建议生成
"""

from .base import (
    STRUCTURAL_CONTENT_TYPES,
    BaseFilter,
    ContentType,
    FilterContext,
    FilterResult,
    detect_content_type,
    generate_smart_read_suggestions,
)
from .head_tail_filter import HeadTailFilter
from .structural_filter import StructuralFilter

__all__ = [
    # 内容类型常量
    "STRUCTURAL_CONTENT_TYPES",
    # 基类和数据结构
    "BaseFilter",
    "ContentType",
    "FilterContext",
    "FilterResult",
    # 过滤器实现
    "HeadTailFilter",
    "StructuralFilter",
    # 工具函数
    "detect_content_type",
    "generate_smart_read_suggestions",
]
