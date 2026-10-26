"""Agent 基类与统一接口。

定义所有 Agent 的抽象基类，约定输入（任务、工具集、上下文）、
输出（结果）与生命周期（prepare/run/stop），支持单 Agent、
ReAct、Planner 等不同策略的扩展。
"""
