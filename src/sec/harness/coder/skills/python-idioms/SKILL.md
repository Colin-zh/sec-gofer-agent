---
name: python-idioms
description: Python 惯用法与风格约束（类型注解、异常、数据结构选择）
when_to_use: 写 Python 代码时
---
写 Python 时遵守：

1. **类型注解**：公开函数的参数和返回值都要注解；文件头加 `from __future__ import annotations`。
2. **数据结构**：有序用 `list`、去重用 `set`、映射用 `dict`、不可变用 `tuple`。
3. **异常**：捕具体异常，不裸 `except Exception`（除非有明确理由并注释）。
4. **上下文管理器**：文件 / 连接用 `with`，不手写 `close()`。
5. **推导式**：简单映射/过滤用推导式；嵌套超过一层就拆成循环。
6. **可变默认参数**：禁止 `def f(x=[])`，用 `None` 哨兵。
7. **路径**：用 `pathlib.Path`，不拼字符串路径。
