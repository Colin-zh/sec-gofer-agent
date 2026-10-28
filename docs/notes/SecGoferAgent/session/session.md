---
tags: [session, design]
所属模块: src/sec/session/session.py
---

# 会话设计

> 对应源码：`src/sec/session/session.py`（P2 实现）
> 精华版：只记决策与关键机制。

## 职责（先看这个）

**Session = 一次 Agent 运行的会话树**：消息组成树（每条有 `id + parent_id`），`active_leaf` 指向当前执行点。支持从历史某点分支、fork、clone。

```python
session = Session(id="s1")
session.append(message)                       # 沿当前分支追加一条
session.append_many([msg1, msg2])            # 批量追加（串成链）
history = session.history()          # active_leaf 回溯到根 = 给模型的消息序列
new_branch = session.fork(parent_id) # 从历史某点开新分支（后置）
```

## 核心抽象（重点代码 + 说明）

### 1. SessionEntry：树节点

```python
@dataclass
class SessionEntry:
    id: str                       # 节点唯一 id
    parent_id: str | None         # 父节点；根为 None
    message: AnyMessage           # 消息内容（P2 节点即消息）
```

> `seq`（全局序号）后置分支时再加：区分同层多孩子顺序（见 [[session_store]] 的 models 字段预留）。

### 2. Session：会话树（内存对象）

```python
@dataclass
class Session:
    id: str
    version: int                  # 乐观锁版本号（与 [[session_store]] 一致）
    entries: dict[str, SessionEntry]   # 节点索引
    active_leaf_id: str           # 当前分支叶子

    def history(self) -> list[AnyMessage]: ...   # active_leaf 回溯到根
    def append_many(self, messages) -> list[SessionEntry]: ...  # 批量追加（链）
    def fork(self, parent_id: str) -> str: ...   # 从历史某点开新分支（后置）
```

### 3. 与 storage 的分工

| | Session（内存态） | SessionStore（持久化） |
| --- | --- | --- |
| 作用 | 运行时快速读写、分支 | 落盘、跨实例共享 |
| 生命周期 | 一次运行内 | 跨运行、跨实例 |

**模式**：Session 操作后，委托 [[session_store]] 用「批次 append + active_leaf_id」持久化（乐观锁 `version`）。

## 关键决策

### 决策 1：会话树（branch），而非线性列表

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 线性列表 | 消息按时间 append | 简单 | 无法从历史某点重新生成 / 分支 | 低 |
| B. 树（branch） | 每条 entry 有 id + parent_id | 分支、fork、clone | 树结构 + active_leaf 管理 | 高 |

**选择 B**。收益：从历史某点继续（新分支）、fork、clone、压缩摘要插入 summary 节点。

### 决策 2：active_leaf 回溯得历史

读取「给模型的消息序列」= 从 `active_leaf` 沿 `parent_id` 回溯到根。这保证：
- 切换 active_leaf = 切换分支，历史随之切换
- 分支操作只改 `active_leaf_id`，不动历史节点

### 决策 3：Session 内存对象 + SessionStore 持久化分离

Session 内存态，持久化委托 [[session_store]]（门面 SQL/内存切换）。

## 参考分析（开源框架）

| 框架 | 会话 | 借鉴点 |
| --- | --- | --- |
| **pi**（开源） | 会话树 | active branch 提供历史、fork/clone |
| **OpenAI Agents SDK** | Session + 持久化 | 会话内存态 |
| **LangChain** | BaseChatMessageHistory | 历史抽象 |

本设计复用 pi 式「树 + active branch」，active_leaf 回溯取历史、fork 开分支。

## P 阶段

- P2：树 + active_leaf + 线性追加（沿当前分支 append）
- 后置：fork / clone / summary 节点

## 相关

- [[state]]（会话状态机，run 级）
- [[session_store]]（持久化，批次 append + active_leaf）
- [[message]]（树节点内容）
- [[runner]]（运行前恢复、运行后保存）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
