"""DataCompyScore：两份 CSV 数据的行/列级对齐（datacompy，非 LLM）。"""

from __future__ import annotations

import typing as t
from io import StringIO

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult

__all__ = ["DataCompyScore"]


class DataCompyScore(Metric):
    def __init__(
        self,
        mode: t.Literal["rows", "columns"] = "rows",
        metric: t.Literal["precision", "recall", "f1"] = "f1",
        name: str = "data_compare_score",
        threshold: float | None = None,
    ) -> None:
        if mode not in ("rows", "columns"):
            raise ValueError("mode must be 'rows' or 'columns'")
        if metric not in ("precision", "recall", "f1"):
            raise ValueError("metric must be 'precision', 'recall' or 'f1'")
        try:
            import pandas as _pd

            try:
                # datacompy 0.x：`Compare`
                from datacompy.core import Compare as _Compare  # type: ignore[import-not-found]
            except ImportError:
                try:
                    from datacompy import Compare as _Compare  # type: ignore[import-not-found,attr-defined]
                except ImportError:
                    # datacompy 1.x：`Compare` → `PandasCompare`
                    # （构造与 `count_matching_rows`/`column_stats` 兼容）
                    from datacompy import PandasCompare as _Compare  # type: ignore[import-not-found,attr-defined]
        except ImportError as exc:
            raise ImportError(
                "pandas + datacompy are required for DataCompyScore. "
                "Install them with `uv pip install datacompy`（或 `sec[eval]` extra）"
            ) from exc
        self._pd = _pd
        self._Compare = _Compare
        self.name = name
        self.mode = mode
        self.metric = metric
        self._init_threshold(threshold, 0.5)

    async def ascore(self, reference: str, response: str) -> MetricResult:
        try:
            ref_df = self._pd.read_csv(StringIO(reference))
            res_df = self._pd.read_csv(StringIO(response))
        except Exception as exc:  # noqa: BLE001
            return self._result(0.0, reason=f"CSV 解析失败: {exc}", status="error")

        compare = self._Compare(ref_df, res_df, on_index=True)
        if self.mode == "rows":
            matching = compare.count_matching_rows()
            recall = matching / ref_df.shape[0] if ref_df.shape[0] > 0 else 0.0
            precision = matching / res_df.shape[0] if res_df.shape[0] > 0 else 0.0
        else:
            matched_cols = len([c for c in compare.column_stats if c["unequal_cnt"] == 0])
            recall = matched_cols / ref_df.shape[1] if ref_df.shape[1] > 0 else 0.0
            precision = matched_cols / res_df.shape[1] if res_df.shape[1] > 0 else 0.0

        if self.metric == "precision":
            score = precision
        elif self.metric == "recall":
            score = recall
        else:
            score = 2 * precision * recall / (precision + recall) if precision + recall > 0 else 0.0
        return self._result(float(score), reason=f"precision={precision:.3f} recall={recall:.3f}")
