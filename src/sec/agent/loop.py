"""Agent 主循环（ReAct Loop）。

实现 plan → act → observe → reflect 的执行循环：驱动模型推理、
选择工具、执行工具并回填结果，直到任务完成或命中停止条件。
支持中间结果产出。
"""
