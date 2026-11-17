---
name: pytest
description: pytest 测试编写规范（命名、fixture、断言、参数化、隔离）
when_to_use: 写或跑 pytest 测试时
---
写 pytest 测试：

1. **命名**：文件 `test_*.py`，函数 `test_*`，类 `Test*`。
2. **fixture**：重复的 setup 抽成 `@pytest.fixture`，别在每个测试里复制。
3. **断言**：直接 `assert`，不用 `self.assertEqual`；失败信息写清「期望 vs 实际」。
4. **参数化**：同一逻辑多种输入用 `@pytest.mark.parametrize`。
5. **隔离**：测试之间不共享可变状态；临时文件用 `tmp_path` fixture。
6. **先跑后改**：改代码前先跑一次现有测试拿到基线。
