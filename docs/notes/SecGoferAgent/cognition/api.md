---
tags: [memory, design, rag]
所属模块: src/sec/cognition/api.py
---

# 记忆门面设计

> 对应源码：`src/sec/cognition/api.py`（P3 实现）

## 职责（先看这个）

**Memory = 记忆统一门面（事实记忆 + 程序记忆），对外唯一入口**：封装 [[gate]]、[[api]]、[[semantic]]、[[episodic]]，以及 [[consolidation]] / [[conflict]] 的语义写入闭环；程序记忆（[[procedural]]）作为可选属性整合，`load` / `maintain` 从 `memory.procedural` 取。[[knowledge]] 文档导入是独立入口，后置决定是否整合。

```python
memory = Memory(embedder, db, provider, procedural=procedural_store)
result = await memory.retrieve(query)     # 事实记忆：gate 门控 → 并行检索 → 聚合
result = await memory.remember(messages)  # 事实记忆：提取 → 门控 → 冲突 → 写入
snapshot = await memory.procedural.load(context)   # 程序记忆（可选）：加载
result = await memory.procedural.maintain(...)     # 程序记忆（可选）：维护
```

## 核心抽象（重点代码 + 说明）

### 宿主使用方式

Memory 是长期记忆操作门面，不是 Agent 运行管理器。同一对象可以服务多个用户；用户 scope 随操作传入，不在共享对象中保存可变的“当前用户”或“当前 Session”。provider、embedder、Database 由宿主构造并管理生命周期，Memory 不接管关闭。

| 接口 | 职责 | 宿主使用场景 |
| --- | --- | --- |
| retrieve(query, *, scopes=...) | 检索该用户的长期记忆（scopes 必填） | 回答前查询证据 |
| remember(messages, *, scope=...) | 整理宿主指定内容，不维护 Session 进度 | 导入历史或显式整理内容 |
| maintain(session, store, *, scope=...) | 处理当前路径未整理完整 turn，原子提交结果与进度 | 会话维护与失败重试 |

三个操作均为 async 接口；**`scopes` 必填、remember/maintain 的 `scope` 无默认值**——
多租户下「不传 scope」等价「查所有用户」，是最危险的默认值，因此全部去掉：

```python
memory = Memory(embedder, db, provider)
store = SessionStore(backend="database", database=db)

evidence = await memory.retrieve("用户偏好的检查流程是什么？", scopes=(user_id,))
result = await memory.remember(messages, scope=user_id)
result = await memory.maintain(session, store, scope=user_id)
```

显式 maintain 要求传入已经创建/加载并持久化的 Session，store 与 Memory 使用同一 Database；session/store 的参数不成为 Memory 内部长期状态。重启后宿主可使用 store.load 和 Session.from_snapshot 恢复再维护。remember 不把任意输入伪装成已处理的会话来源，不写 consolidated。结果类型与 MemoryMaintenanceError 均可从 sec.memory 导入。

日常聊天由运行入口自动接线，宿主无需手动调用 remember：

```python
result = await run(
    settings,
    registry,
    system_prompt,
    task,
    memory=memory,
    user_id=user_id,              # 唯一身份入口（会话归属 + 记忆 scope + procedural 用户）
    memory_maintenance_threshold=5,
    store=store,
    session_id=session_id,
)
```

5 仅为示例，不是默认阈值。runner 将同一用户 scope 传入回答前检索，并注册本次 run 的 turn_end 维护监听器；不传维护阈值时只检索，不自动维护。宿主通过 result.memory_maintenance 查看成功/失败报告，显式 maintain 的失败则向调用方抛错。

maintain 与 remember 共享 Consolidator 的提取和候选处理逻辑；maintain 事务外 prepare，事务内 commit，remember 保留独立写入路径且不写覆盖。Memory 不注册 hook、不管理运行状态或队列，也不自动写 Procedural 文件或导入 Knowledge。核心约束见 [[记忆总览#维护操作与 hook 接入]]。

### 当前实现

```python
class Memory:
    def __init__(self, embedder, db, provider, *, backend="sqlite"):
        # 内部组装：keyword_index / semantic / episodic / gate / retriever / conflict / consolidator

    async def retrieve(self, query: str, top_k: int = 5) -> EvidenceBundle:
        # 1. gate.decide(query) → 要不要检索 + 提炼 query
        # 2. Retriever.hybrid（默认三路：BM25 + 向量 + 时间 → RRF）
        # 3. _to_bundle 把 SearchHit 转回 EvidenceBundle（结构不变）

    async def remember(self, messages: list[AnyMessage]) -> ConsolidationResult:
        # 从对话提取候选，经 gate / conflict 写入 semantic

    async def maintain(self, session, store, *, scope) -> MaintenanceResult:
        # 拆三步（每个完整 turn 为原子提交单位）：
        #   _validate_persisted → 校验维护来源与持久化会话一致
        #   _prepare_turn → 事务外：构建 Episodic + 预计算向量 + 提取候选
        #   _commit_turn → 事务内：写 Episodic/Semantic + 更新覆盖标记
```

### 读/写/维护三条链路

```text
读：   memory.retrieve(query)
        → gate.decide（要不要检索 + 提炼 query）
        → Retriever.hybrid（三路 RRF：BM25 + 向量 + 时间）
        → SearchHit → _to_bundle → EvidenceBundle（结构不变）

写：   memory.remember(messages)
        → consolidator.consolidate
        → _extract（LLM 提取候选）→ _find_related（找相关旧记忆）
        → gate.evaluate（write/skip/update/conflict）
        → conflict.resolve（upgrade/supersede）→ semantic.add/expire

维护： memory.maintain(session, store, scope)
        → _validate_persisted（校验来源一致，乐观锁）
        → 每个 turn：
            _prepare_turn（事务外：Episodic + 向量 + LLM 提取）
            → _commit_turn（事务内：标记 + 写索引 + 写记忆）
```

### 维护的核心三步（示例）

场景：session 树有一个「我喜欢小狗」的完整 turn，调用 `maintain`。

**① _validate_persisted（事务外，乐观锁）**

```python
snapshot = await store.load(session.id)
if (
    snapshot.version != session.version
    or snapshot.active_leaf_id != session.active_leaf_id
):
    raise ValueError("maintenance Session is not the persisted current version")
# 每个 entry 也与持久化一致，防止「别人改了会话」后基于过时来源维护
```

**② _prepare_turn（事务外，慢操作不持锁）**

```python
records = []  # (EpisodicRecord, 向量)
for entry in turn:
    record = EpisodicRecord(session.id, entry.id, entry.message.text, "message", ...)
    records.append((record, await episodic.prepare(record.text)))   # embedding（慢）

prepared = await consolidator.prepare(messages, scope, event_id)   # LLM 提取 + 向量（慢）
```

**③ _commit_turn（事务内，原子）**

```python
async with db.session() as transaction:
    await store.update_metadata(...)                      # ① 标记 consolidated=True
    for record, emb in records:
        await episodic.add_prepared(record, emb, transaction)   # ② 写消息索引
    result = await consolidator.commit(prepared, transaction)    # ③ 写语义记忆
    await transaction.commit()                            # 原子：全成功或全回滚
```

> **为什么三步**：慢的 embedding/LLM 放事务外（不锁库），快的写入放事务内（原子），中间用乐观锁防并发。

## 关键决策

### 决策：门面（一个对象），而非组件组装暴露给调用方

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 组件组装 | 调用方自己组装 gate+retriever+store | 灵活 | 调用方繁琐，暴露内部 |
| B. 门面（LangChain/OpenAI/ADK） | 一个 Memory 对象封装内部 | 调用方简单 | 内部封装 |

**选择 B**。「记忆」对调用方是整体能力；组件可插拔是框架内部的事（门面内部换组件，调用方无感）。

### 显式维护的配合接口

**当前实现**：Memory 协调检索、显式 remember 和 maintain；维护按完整 turn 建立 Episodic 索引、整理 Semantic 并提交来源覆盖。

maintain(session, store, *, scope) → MaintenanceResult。来源取自 Session.unconsolidated_turns(scope)，宿主与 hook 共用，不受自动阈值 N 限制。按 turn 准备并原子提交结果与覆盖，成功后同步传入 Session；失败抛 MemoryMaintenanceError，包含失败来源和已提交明细。配置不兼容直接抛 ValueError，维护阶段异常以原异常作为 cause 保留。

用户 scope 同时用于维护写入、相关事实查找和检索；retrieve 的 scope 覆盖门控后的两层查询。已有 remember 保留，但无 Session 来源时不标记覆盖。详细流程、存储兼容约束与验收统一见 [[记忆总览#维护操作与 hook 接入]]，不新增运行协调模块。

### 整理模型与结果边界

当前 gate 与整理共用构造 Memory 时传入的 provider；本次维护继续复用，不自动选择 cheap model 或增加独立模型配置。模型拆分不作为当前开发前置选择。

维护结果区分索引、整理与失败阶段；自动失败通过 RunResult 报告，不把完整用户回答判为 FAILED，显式失败向调用方抛错，见 [[记忆总览#维护操作与 hook 接入]]。不以“全零成功”表示模型/解析失败，不新增 job 状态机。

## 当前调用与错误边界

- retrieve 在 gate 判定无需检索时返回 status="empty"；通过后查询 Semantic/Episodic。
- remember 由宿主显式调用；自动接入调用 maintain，建立原始节点 Episodic 索引与 Semantic 整理覆盖，不修改用户规则文件。
- ConsolidationResult 提供汇总和逐条写入明细；提取失败与非法结果明确传播，合法 entries=[] 才是空候选，具体边界见 [[consolidation]]。
- 检索策略层（[[检索总览]]）已记录 `failed_branches`，但 `Memory._to_bundle` 尚未把部分失败透出为 partial/failed（全空才 empty），见 [[api]] 的实现差距。

### 失败可观测（写入侧）

- `add`/`add_prepared` 把「向量 + BM25」放同一事务，BM25 失败抛 `KeywordSyncError`，整体回滚（无「向量有、BM25 无」半成品）。
- `maintain` 捕获 `KeywordSyncError` 时 stage 细分 `"keyword"`（区分「向量失败 commit」vs「BM25 失败 keyword」）+ `logging.warning` 记录。
- 文件行为资源使用 run(procedural=..., procedural_context=...)，不因 Memory gate 关闭而跳过。

## 参考分析

| 框架 | 门面 | 借鉴点 |
| --- | --- | --- |
| **LangChain** | `memory=` 一个 Memory 对象 | 门面 |
| **OpenAI Agents SDK** | `memory=` MemoryABC | 门面 |
| **Google ADK** | MemoryService | 服务门面 |

## 相关

- [[gate]]（门控，内部组件）
- [[api]]（检索器，内部组件）
- [[semantic]] / [[episodic]]（存储，内部组件）
- [[记忆总览]]（架构导航）
- [[consolidation]] / [[conflict]]（已实现的语义写入）
- [[procedural]]（独立的行为资源入口）
