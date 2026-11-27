"""CompactScore：结构化上下文压缩质量（sec 自有，替代 `CompressionQuality`）。"""

from sec.evaluation.metrics.collections.compact_score.metric import CompactScore, parse_dimensions

__all__ = ["CompactScore", "parse_dimensions"]
