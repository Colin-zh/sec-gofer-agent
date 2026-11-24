"""跑前校验：分类器与样本的 `expected_labels` 是否对得上（**两个方向**）。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sec.evaluation.classifiers.base import Classifier

__all__ = ["validate_classifiers"]


def validate_classifiers(
    samples: Sequence[Any],
    classifiers: Sequence[Classifier],
) -> None:
    """跑前校验（与 deepeval `validate_classifiers` 对齐）。

    | 情况 | 处理 |
    | --- | --- |
    | 期望值不在该分类器的合法标签里 | **报错**（一定会错，没有歧义） |
    | 名字不在本次 run 里 | **警告**（数据集可以携带本次不跑的 classifier 的期望） |
    | 两个分类器同名 | 报错（结果无法归属） |
    """
    if not classifiers:
        return
    names = Counter(c.name for c in classifiers)
    duplicates = sorted(name for name, count in names.items() if count > 1)
    if duplicates:
        raise ValueError(f"分类器名字必须唯一，重复：{', '.join(duplicates)}")

    by_name = {c.name: c for c in classifiers}
    unknown: Counter[str] = Counter()
    for sample in samples:
        mapping = getattr(sample, "expected_labels", None) or {}
        for key, value in mapping.items():
            classifier = by_name.get(key)
            if classifier is None:
                unknown[key] += 1
                continue
            legal = [label.name for label in classifier.labels]
            if value not in legal:
                raise ValueError(
                    f"expected_labels[{key!r}] = {value!r} 不是分类器 {key!r} 的合法标签；"
                    f"可选：{', '.join(legal)}"
                )

    if unknown:
        from sec.utils.logging import get_logger

        details = ", ".join(f"{key!r}({count})" for key, count in sorted(unknown.items()))
        get_logger(__name__).warning(
            "expected_labels 里有本次 run 不存在的分类器：%s；这些期望被忽略", details
        )
