"""GoalAccuracy 三个口径：有金标 / 无金标 / 逐单元合成。"""

from sec.evaluation.metrics.collections.goal_accuracy.metric import (
    GoalAccuracyComposite,
    GoalAccuracyWithoutReference,
    GoalAccuracyWithReference,
)

__all__ = [
    "GoalAccuracyComposite",
    "GoalAccuracyWithoutReference",
    "GoalAccuracyWithReference",
]
