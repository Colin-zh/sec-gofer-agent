---
tags: [cognition, design, api]
所属模块: src/sec/cognition/api.py
status: implemented
---

# Cognition 门面（api）

> 对应源码：`src/sec/cognition/api.py`
> 依赖：[[cognition/memory/api]]、[[cognition/knowledge/知识总览]]、[[cognition/procedural/程序记忆总览]]
> 上游：[[runtime/runner]]（`run(cognition=)`）、[[agent/agent]]（`Agent._compose`）

## 职责

`Cognition` 是**唯一知道三个认知组件如何组合的地方**：跨源融合检索 + 转发写入。

```python
cognition = Cognition(
    memory=Memory(embedder, db, provider),   # 事实记忆（semantic + episodic）
    knowledge=kb,                            # 外部语料（可选）
    procedural=store,                        # 规则 / 偏好 / 技能（可选）
)

bundle = await cognition.retrieve("发布前要做什么", scopes=("alice",), corpora=("handbook",))
await cognition.remember([Message.user("我喜欢简洁")], scope="alice")
snapshot = await cognition.load_procedural(ProceduralContext(user_id="alice"))
```

**三个组件平级、互不依赖**：

```
cognition/api.py          ← 组合 + 融合（本文件）
cognition/memory/         ← 事实记忆：写、冲突、维护（不认识 knowledge / procedural）
cognition/knowledge/      ← 外部语料：摄入、版本、归档（不认识 memory）
cognition/procedural/     ← 程序记忆：技能 / 用户画像 / 规则（不认识 memory）
```

## 三类成员的角色

在讲构造之前先明确三者的**不同契约**（完整对照见 [[cognition/记忆总览]] 的
「三个子包：平级的记忆类」）：

| | 成员 | 触发 | 接口 |
| --- | --- | --- | --- |
| **检索源** | `SemanticStore` / `EpisodicStore` / `Knowledge` | 有 query 才查 | `vector_search` / `keyword_search` / `time_search` |
| **注入源** | `Procedural`（规则 / 偏好 / 技能） | **每 turn 全量** | `load(context)` → `ProceduralSnapshot` |
| **写入路径** | `Memory`（`remember` / `maintain` / `clear`） | 显式调用 | 一次事务双写 semantic + episodic |

`Cognition.retrieve` 只负责第一类（检索源）的融合；注入走 `load_procedural()`；
写入转发给 `Memory`。**`can_retrieve` 就是「有没有第一类」的标志。**

## 核心抽象

### 1. 构造：全 keyword-only，四个源都可选

```python
def __init__(
    self,
    *,
    memory: Memory | None = None,
    knowledge: Knowledge | None = None,
    procedural: Procedural | ProceduralStore | None = None,
    source_weights: dict[str, float] | None = None,
) -> None: ...
```

| memory | knowledge | `can_retrieve` | 能力 |
| --- | --- | --- | --- |
| ✅ | ✅ | `True` | 事实记忆 + 知识库（完整） |
| ✅ | ❌ | `True` | 只有事实记忆 |
| ❌ | ✅ | `True` | 只有知识库（无门控，`use_gate` 被忽略） |
| ❌ | ❌ | **`False`** | 不检索；若同时传了 `procedural` 就是纯技能场景 |

**`procedural` 不在表里，因为它与检索正交**：

- 它不参与 `Retriever`（没有 `vector_search` / `keyword_search`）
- 它只决定每 turn 往 system prompt 注入什么（规则 / 偏好 / 技能目录）
- 所以**上表四行都可以再叠加 procedural**，`can_retrieve` 不受影响

`Cognition()`（三个都不传）也是合法构造：`can_retrieve=False`、`procedural=None`，
`retrieve()` 恒返回 `empty`，`remember()` / `clear()` / `maintain()` 抛错。

### 2. `can_retrieve`：能力标志，不是运行时猜测

```python
@property
def can_retrieve(self) -> bool:
    return bool(self._retriever.sources)
```

`False` 表示这个实例**不会检索**（没有 memory / knowledge），
`retrieve()` 恒定返回 `EvidenceBundle(status="empty")`。

调用方据此跳过整段检索（[[runtime/loop]] 里 `_retrieve_evidence` 的第一行判断），
而不是「先发一对 `retrieve_started`/`retrieve_completed` 事件、再发现结果是空」。

### 3. `attach_procedural`：`Agent(skills=...)` 的合成点

```python
@classmethod
def attach_procedural(
    cls, cognition: Cognition | None, procedural: Procedural | ProceduralStore | None
) -> Cognition | None: ...
```

| 输入 | 结果 |
| --- | --- |
| 已有 procedural | 原样返回（显式优先） |
| `cognition=None` | 新建只有 procedural 的实例（纯技能） |
| 其余 | 重建一个保留 memory / knowledge 的实例 |

**为什么需要它**：`Procedural` 不碰数据库（只读文件系统），而 `Cognition` 的主构造曾经强依赖 `Memory`。
`Agent(skills="./skills")` 在没有 db 的场景下必须能跑，所以 memory 变成可选，
并在这里完成「技能 → 认知门面」的合并。

### 4. `build`：便捷构造

```python
Cognition.build(embedder, db, provider, knowledge=kb, skills="./skills")
# = Cognition(memory=Memory(...), knowledge=kb, procedural=Procedural(skills=SkillSource(...)))
```

## 关键决策

### 决策 1：融合检索放门面，不放 `Retriever`

| 方案 | 思路 | 问题 |
| --- | --- | --- |
| A. `Retriever` 自己知道三源 | 传 `sources=[semantic, episodic, knowledge]` | 谁负责组这个列表？调用方每次都要组装 |
| B. `Memory` 持有 knowledge | `Memory(..., knowledge=kb)`（**已废弃**） | **同级组件互相依赖**：`memory/api.py` 要 import `procedural` |
| C. `Cognition` 组合 | 只有门面知道三者关系 | 多一层，但依赖方向单向 |

**选择 C**。B 的具体症状：`cognition/memory/api.py` 曾经有
`from sec.cognition.procedural import ProceduralStore`，而 `knowledge` 因为不敢再引入第二个
循环依赖，类型写成了 `Any`。这是「组合职责放错层」的典型信号。

### 决策 2：`memory` 可为空，而不是「必须有检索源」

**为什么不要求至少一个检索源**：纯技能场景是真实需求（`docs/tutorials/tutorial/07-skills.md` 就是），
挡住它就得给 `run()` 加第二个组件参数，违背「组件只有一个入口」。

**代价**（必须写清）：`Cognition(procedural=...)` 的 `retrieve()` 永远空、
`remember()` / `clear()` / `maintain()` 直接抛 `ValueError`。它就是个「程序记忆载体」。

**用 `can_retrieve` 暴露这件事**，让「不会检索」在类型层面可见，而不是靠运行时返回 `empty` 暗示。

### 决策 3：全 keyword-only

| 方案 | 最常用写法 | 问题 |
| --- | --- | --- |
| `memory` 位置 + 其余 keyword | `Cognition(Memory(...))` | 三个源**平级**，凭什么 memory 特殊 |
| 三个都位置 | `Cognition(mem, kb, proc)` | `Cognition(None, None, proc)` 满屏 `None` 占位 |
| **全 keyword-only** | `Cognition(memory=Memory(...))` | 稍长，但调用处自解释 |

**选择全 keyword-only**：三个源平级，且「只有知识库 / 只有 procedural」是少数派，
不该为了它们牺牲位置参数的可读性。

### 决策 4：门控归 `Memory`，`Cognition` 只借用

```python
gate = self._memory.gate if self._memory is not None else None
if use_gate and gate is not None:
    decision = await gate.decide(query, context=context)
```

**为什么不把 gate 搬进 `Cognition`**：门控判断的是「要不要翻**记忆**」——
没有 memory 的实例（纯知识库）不该被它拦。门控逻辑属于事实记忆的读路径
（见 [[cognition/memory/gate]]）。

### 决策 5：三源共享同一个 BM25 实例

```python
if memory is not None:
    keyword_index = memory.keyword_index
elif knowledge is not None:
    keyword_index = knowledge.keyword_index
if memory is not None and knowledge is not None:
    knowledge.attach_keyword_index(keyword_index)   # ← 写入与检索看到同一份状态
```

**为什么**：`keyword_fts` 是**一张表**。如果 `Knowledge` 用自己的实例写入、
`Retriever` 用 `Memory` 的实例检索，两者操作同一张表虽不冲突，但
「先建了自建实例、后被替换」会让 `ensure_table()` 的时机变得难追踪。
统一成一个实例，语义是「一条索引，多个写入方」。

## 与 CoALA 的对应

| CoALA | 实现 | 归属 |
| --- | --- | --- |
| Semantic Memory | `SemanticStore` | `memory/` |
| Episodic Memory | `EpisodicStore` | `memory/` |
| Procedural Memory | `Procedural` / `ProceduralStore` | `procedural/` |
| External knowledge | `Knowledge` | `knowledge/` |
| Working Memory | `ContextManager` + `Session` | `runtime/context.py` |
| Decision Procedure | `run_loop` | `runtime/loop.py` |
| Internal actions | `retrieve` / `remember` / `maintain` | 本文件转发 |
| External actions | `Tool` | `tools/` |

CoALA 只规定**职责分类**，不规定包结构。我们让 memory / knowledge / procedural 物理独立，
是因为三者的**生命周期与检索方式不同**（数据库表 vs 文件系统；检索 vs 全量注入），
而不是为了对齐论文的目录图。

## 参考分析

| 框架 | 组合方式 | 与本实现的差异 |
| --- | --- | --- |
| **CoALA**（论文） | 概念分层，无实现约束 | 我们把它落成三个互相不依赖的包 + 一个门面 |
| **LangChain** | `VectorStoreRetriever` 各自独立，`MultiRetriever` 组合 | 我们是同一份 `Retriever` + 不同 source，共享 BM25 实例 |
| **LlamaIndex** | `ComposableGraph`（索引组合） | 它在**索引**层组合，我们在**门面**层组合，source 仍各自持存储 |
| **Letta / MemGPT** | 单一 `AgentState` 打包所有记忆 | 我们刻意不打包：多租户下三种记忆的授权边界不同 |

**共同点**：没有框架让「记忆门面」去 import「知识库」——那正是我们重构掉的东西。

## 未实现

| 能力 | 状态 |
| --- | --- |
| 跨源去重（同内容在 knowledge 和 memory 各有一份） | ❌ 现在靠 `source_weights` 让 knowledge 排前，不去重 |
| 按源独立开关检索（只要 memory、不要 knowledge） | ❌ 现在靠 `corpora=` 过滤，不能整体关掉某源 |
| `Cognition` 级别的统一 `clear`（含 knowledge / procedural） | ❌ 只转发 memory 的 `clear` |
| 检索结果缓存 | ❌ 每次 run 都查 |

## 对应实现

> `src/sec/cognition/api.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 48 | `class Cognition` | 认知门面：把「事实记忆 + 知识 + 程序记忆」当一个整体用。 |
| 278 | `def as_skill_source` | 把「目录路径」或 `SkillSource` 统一成 `SkillSource`。 |

## 相关

- [[cognition/memory/api]] —— 事实记忆（写 / 冲突 / 维护）
- [[cognition/knowledge/api]] —— 知识库摄入与版本
- [[cognition/procedural/api]] —— 程序记忆加载与维护
- [[cognition/evidence]] —— `EvidenceBundle` / `to_bundle` / `rerank_by_source`
- [[cognition/记忆总览]] —— 包级导航与 CoALA 分类
- [[runtime/runner]] —— `run(cognition=)` 的唯一组件入口
