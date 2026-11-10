---
tags: [cognition, memory, design, consolidation]
所属模块: src/sec/cognition/memory/consolidation.py
status: implemented
---

# 记忆整合（consolidation）

> 对应源码：`src/sec/cognition/memory/consolidation.py`（297 行）

## 职责

**从对话提取事实 → 门控 → 冲突判定 → 写入语义记忆**。

```python
consolidator = MemoryConsolidator(provider, semantic, gate, conflict)
result = await consolidator.consolidate(messages, scope="alice")
# ConsolidationResult(extracted=3, written=2, skipped=1, superseded=0, entries=(...))
```

## 核心类型

```python
@dataclass(frozen=True, slots=True)
class ConsolidationEntry:
    """单条候选的处理明细。"""
    content: str
    action: Literal["write", "skip", "update", "supersede", "conflict"]
    reason: str = ""
    memory_id: str | None = None

@dataclass(frozen=True, slots=True)
class ConsolidationResult:
    extracted: int      # 提取到几条候选
    written: int        # 实际写入
    skipped: int        # 门控跳过
    superseded: int     # 取代旧记忆
    entries: tuple[ConsolidationEntry, ...]   # 逐条明细
```

**为什么要 `entries` 明细**：汇总数字看不出「为什么跳过」。
`entries` 里每条有 `action` + `reason`，出问题能定位。

## 两个入口：`consolidate` vs `prepare` + `commit`

```python
# ① 独立使用（一次事务一次性写）
await consolidator.consolidate(messages, scope="alice")

# ② 维护流程（事务外准备 → 事务内提交）
prepared = await consolidator.prepare(messages, scope="alice", event_id=end_id)
async with db.session() as tx:
    result = await consolidator.commit(prepared, tx)
```

**为什么要拆**：

| 阶段 | 耗时 | 能否进事务 |
| --- | --- | --- |
| `prepare`：LLM 抽取 + embedding | 几十~几百 ms | ❌ 同步阻塞 DB 事务 |
| `commit`：查相关 + 冲突 + 写入 | 毫秒 | ✅ |

维护时如果把 LLM 调用放进事务，会把事务持有时间从毫秒拉到秒级，
并发场景下直接锁死。

## 提取的 prompt 设计（`_EXTRACT_SYSTEM`）

```
你是记忆提取器。从对话中提取可复用、稳定的信息（用户偏好、事实、决策），
只提取明确表达的。

content 是自包含的陈述句（不依赖上下文）；
每条 content 只含一个事实/偏好，不合并多主题（原子性）；
subject 是简短名词短语（关于谁）。

忽略问候、闲聊、命令、问题，以及关于记忆或系统状态的陈述；
不提取一次性信息、未验证猜测、模型内部推理，不从未陈述的含义推断。
```

**四组约束**：

| 组 | 约束 | 为什么 |
| --- | --- | --- |
| 形式 | 自包含、原子 | 便于检索与 supersede |
| 范围 | 只提「明确表达的」 | 猜测会污染记忆 |
| 排除 | 问候/闲聊/命令/问题 | 无长期价值 |
| 排除 | 一次性信息、未验证猜测、模型推理 | 会过时或本来就错 |

**特别排除「关于记忆或系统状态的陈述」**：用户说「记住我说的话」不该变成一条记忆。

## `_is_ephemeral` —— 二次过滤

模型有时会返回「没有可提取的信息」这类**内容而非空数组**：

```python
_EPHEMERAL_MARKERS = ("no memory", "没有可提取", "无需记忆", ...)

def _is_ephemeral(content: str) -> bool:
    lowered = content.lower()
    return any(marker in lowered for marker in _EPHEMERAL_MARKERS)
```

**为什么**：prompt 说了「返回空数组」，但模型仍可能写「无」。过滤掉这类伪条目。

## 写入闭环（`_apply`）

```python
for cand, embedding in candidates:
    related = await self._find_related(cand, embedding, transaction)   # 同 subject + type
    decision = self._gate.evaluate(cand, related)                      # 写方向门控
    if decision.action == "skip":
        skipped += 1; continue
    if related and self._conflict.detect(cand, related[0].entry):
        resolution = self._conflict.resolve(cand, related[0][0], related[0][1])
        if resolution.action == "supersede":
            await self._semantic.supersede(resolution.superseded_id)
            superseded += 1
    doc_id = await self._add(cand, embedding, transaction)             # 写入
    written += 1
```

**四步顺序不能变**：找相关 → 门控 → 冲突 → 写。
先冲突后门控会导致「本不该写的记忆把旧的 supersede 了」。

## 关键决策

### 决策 1：提取失败明确传播，不伪装成空候选

```python
async def _extract(self, messages) -> list[MemoryEntry]:
    """模型失败或非法结果明确传播，不伪装成空候选。"""
    response = await self._provider.complete(...)
    if response.stop_reason != "stop" or response.tool_uses:
        raise ValueError("memory extraction did not complete normally")
    return _parse_entries(response.text)
```

| 方案 | 问题 |
| --- | --- |
| A. 失败返回 `[]` | 维护流程以为「没有新记忆」，实际是失败了 → 静默丢数据 |
| **B. 抛异常** | ✅ `MemoryMaintenanceError` 记录 `stage="prepare"`，可重试 |

**这是「不静默降级」的典型**：提取是核心功能，失败必须可见。

### 决策 2：`_parse_entries` 严格校验

```python
if not isinstance(data, dict):
    raise ValueError("memory extraction must be an object")
if not isinstance(entries, list):
    raise ValueError("memory extraction entries must be a list")
for e in entries:
    if not isinstance(content, str) or not content.strip():
        raise ValueError("content must be nonempty")
    if not isinstance(typ, str) or typ not in _VALID_TYPES:
        raise ValueError("invalid memory extraction type")
    if source not in ("user", "assistant"):
        raise ValueError("invalid memory extraction source")
```

**为什么严格**：非法类型（如 `type="bad"`）写进库里会污染检索过滤。

### 决策 3：`subject` 相同才做冲突检测

```python
def _find_related(...):
    """找同 subject + 同 type 的已有记忆。"""
    return tuple(
        (h.id, h.entry) for h in hits
        if h.entry.subject == candidate.subject
        and (candidate.subject is not None or h.entry.content == candidate.content)
    )
```

**`subject is None` 时退化为按 content 完全相同**——没有主体就只能靠「一字不差」判断。

### 决策 4：`call_kind` 标记

```python
with call_kind(CallKind.MEMORY_EXTRACT):
    response = await self._provider.complete(...)
```

`result.aux_usage` 里能看到抽取花了多少 token。

## 参考分析

| 框架 | 记忆提取 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **Mem0** | LLM 提取 + 事实去重 | 提取 + 冲突解决的完整闭环 | 它用「图」存关系，我们用向量 |
| **Letta / MemGPT** | 分页记忆 + 自我编辑 | 主动管理 | 它让模型自己改记忆，我们从对话抽 |
| **Zep** | 自动事实抽取 + 时序图 | 时间维度 | 我们只有 supersede |
| **CoALA**（论文） | 三类记忆 + 整合 | 语义/情景/程序分层 | 我们加了 knowledge 第四类 |

**共识**：**LLM 提取 + 结构化去重**是主流；纯向量相似度去重会漏掉「语义矛盾」。

## 未实现

| 能力 | 状态 |
| --- | --- |
| `CandidateFact` / `Consolidator`（目标名） | ❌ 当前是 `MemoryEntry` / `MemoryConsolidator` |
| 语义矛盾判断 | ❌ 结构化判定（见 [[cognition/memory/conflict]]） |
| 提取结果的自我校验（重试） | ❌ 失败直接抛 |
| 关系抽取（A 是 B 的上司） | ❌ `relationship` 只是文本 |

## 对应实现

> `src/sec/cognition/memory/consolidation.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 55 | `class ConsolidationEntry` | 单条候选的处理明细。 |
| 66 | `class ConsolidationResult` | 整合结果（汇总 + 逐条明细）。 |
| 76 | `class MemoryConsolidator` | 写入闭环：提取候选 → gate 写方向 → conflict → 写入。 |

## 相关

- [[cognition/memory/semantic]]（写入目标）
- [[cognition/memory/gate]]（写方向门控）
- [[cognition/memory/conflict]]（冲突判定）
- [[cognition/memory/maintenance]]（谁调 `prepare` / `commit`）
