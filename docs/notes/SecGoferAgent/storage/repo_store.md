---
tags: [storage, design]
所属模块: src/sec/storage/repo_store.py
---

# 行为资源版本仓库（RepoStore）

> 已从 `memory/procedural_repository.py` 移入 storage（`repo_store.py`，类名 `RepoStore`）。Git 仓库是存储层职责，与 engine/vector_store/session_store 并列。

## 职责

专用本地 bare Git 仓库存储三类受管行为资源的已发布版本，不使用项目工作区，不提供远程同步，不负责模型提取或 Session 进度。核心选择见 [[记忆总览#Procedural 维护、版本与外挂技能包（已确认方向，尚未实现）]]。

## 接口

### 构造与版本

- `RepoStore(path, scope=..., initialize=False)`：与用户绑定；只有显式 initialize 才能在空/不存在的目录创建。拒绝普通项目仓库或用户不匹配的仓库。
- `revision`：当前发布的 HEAD（完整 commit ID）。

### 七个核心方法（本质是 git 命令封装）

| 方法 | 使用场景 | git 命令 | 说明 |
| --- | --- | --- | --- |
| `read(path, revision)` | 读已发布内容（USER.md/规则/技能正文） | ls-tree + cat-file | 文件不存在返回 None；一次 snapshot 保证单请求版本一致 |
| `files(prefix, revision)` | 列用户资源（技能目录发现） | ls-tree | 过滤 `.sec-memory` 内部记录，只列用户资源 |
| `receipt(source)` | 断点恢复：Git 成功而进度失败 | log --diff-filter=A | 返回「来源 identity」首次发布的 commit；身份不匹配报错 |
| `publish(changes, ...)` | 维护器提交规则/技能变更 | commit-tree + update-ref | HEAD CAS；来源重放返回原 commit；无变更不空提交 |
| `history(limit)` | 查看版本历史 | log -<limit> | 最新在前 |
| `diff(old, new)` | 对比两个版本差异 | diff | 文本 diff，禁用外部 diff/textconv |
| `restore(revision, ...)` | 恢复旧版本 | 重建 tree/commit | 新 commit 不改写历史；保留当前来源回执 |

### 同步 I/O

接口为同步本地 I/O，异步加载/维护通过 `asyncio.to_thread` 调用。repo 内 `.sec-memory` 为所有权/来源回执保留区，不能由外部 changes 改写。

### 使用示例

```python
store = RepoStore("~/.sec-memory/alice.git", scope="alice", initialize=True)

# 读：当前版本 / 历史版本
current = store.read("USER.md")
old = store.read("USER.md", revision=store.history()[1])   # 上一版

# 列：技能目录发现
store.files("skills/")            # → ("skills/deploy/SKILL.md", ...)

# 发布：提交规则变更（None = 删除）
commit = store.publish(
    {"USER.md": "用中文回答\n", "rules/old.md": None},
    source="alice|session_1|entry_2|preferences|USER.md",   # 不透明来源 identity
    reason="用户采纳简洁回复规则",
    expected_revision=store.revision,
)

# 回执：断点恢复（Git 成功但进度失败时，重试先查）
published = store.receipt("alice|session_1|entry_2|preferences|USER.md")  # → commit 或 None

# 历史 / 差异
store.history(3)                                    # 最近 3 个 commit
store.diff(store.history()[1], store.history()[0])  # 上一版 → 当前版

# 恢复：回滚到旧版本（新 commit，不改写历史）
restored = store.restore(
    store.history()[1],
    source="restore_manual",
    reason="回滚规则",
    expected_revision=store.revision,
)
```

## 发布契约

私有临时 index 准备 tree/commit，以 expected_revision 比较并交换发布引用；无共享工作区/index 暂存，不 reset 或覆盖人工文件。失败可能留下不可达 Git 对象，但不激活未发布资源。

历史内容通过 Git blob 加载，不通过任意 revision/ref 表达式或可执行命令；路径和 revision 校验，子进程无 shell。库使用固定本地作者身份，不修改全局配置，提交附来源/原因与协作 trailer。初始化/发布/恢复只发生在宿主明确授权的记忆仓库中。

## 验证

使用临时真实 Git 仓库验证初始化、用户绑定、读取/删除、来源幂等、空变更、并发 HEAD 冲突、引用发布失败、非法路径/ref 以及非破坏性恢复。不会提交项目仓库。

## 对应实现

> `src/sec/storage/repo_store.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 26 | `class RepoStore` | Local Git-as-memory storage; only a successful HEAD CAS publishes a write. |

