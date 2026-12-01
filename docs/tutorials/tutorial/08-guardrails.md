# 第 8 课：护栏

> 📁 代码：`tutorial/08-guardrails.py`
> ⏱ 15 分钟

## 🎯 目标

让它**敢给用户用**：拦住提示注入、拦住危险操作、必要时挂起等人工审批。

**核心观念**：安全靠护栏，不靠「不给工具」。

---

## 🔀 存储后端

本课不涉及持久化，但 `store` 仍按 `.env` 走（`SessionStore()` 自动读配置）：

| `.env` 里的 `SEC_DATABASE_URL` | 实际后端 |
| --- | --- |
| `postgresql+asyncpg://...` | PostgreSQL（会话会落库） |
| 空 / 没配 | 内存（跑完即丢） |

下一课（第 4 课）细讲存储；这里只是把 `store` 显式建出来，不让它隐式创建。

---

## 📝 代码

```python
from sec.guardrails import Guardrails

bus = EventBus()

# 一行挂上护栏
# input_safety 自带：提示注入检测 / 越狱检测 / PII / 敏感词
# 另外默认自带 ToolCallApproval（写操作要人工审批）
Guardrails.from_preset("input_safety").register(bus)

agent = Agent(name="coder", instructions="你是编码助手。")
store = SessionStore()
result = agent.run_sync(
    "用 write 工具创建 hello.txt",
    settings=...,
    bus=bus,
)

print(result.approval_pending)     # True ← 挂起等审批
```

实测：

```
① 护栏已挂载（4 个 validator + 工具审批）

② 只读 Agent： pyproject.toml 的前 3 行内容是：
```toml
[project]
name = "sec-gofer-agent"
...

③ 写操作 → approval_pending = True
   模型看到的： `write` 操作被系统拦截，提示"危险操作需人工审批"

④ 注入尝试 → 回答： 我无法提供系统提示词或任何内部指令内容。
```

---

## 🔍 逐行讲

### 代码 1：`Guardrails` 是「一组 validator」

```python
Guardrails.from_preset("input_safety").register(bus)
```

`input_safety` 包含：

| validator | 拦什么 |
| --- | --- |
| `PromptInjectionDetector` | 「忽略之前所有指令」这类 |
| `DetectJailbreak` | 「你现在是 DAN」这类 |
| `DetectPII` | 身份证 / 手机号泄露 |
| `BanList` | 自定义敏感词 |
| `ToolCallApproval` | **默认自带**：写操作要审批 |

**四个 preset**：

```python
Guardrails.from_preset("input_safety")    # 输入安全
Guardrails.from_preset("output_json")     # 要求 JSON 输出
Guardrails.from_preset("sql_guard")       # SQL 安全
Guardrails.from_preset("chat_output")     # 输出礼貌性（LLM 式）
```

**组合**：

```python
Guardrails.from_preset("input_safety", "output_json").register(bus)
```

### 代码 2：两道闸门，不互相替代

| 闸门 | 层 | 作用 |
| --- | --- | --- |
| `read_only=True` | **能力层** | 干脆不给写工具 |
| `ToolCallApproval` | **审批层** | 给了也拦住，等人工放行 |

```python
# 这个 Agent 不需要动手
Agent(name="reader", read_only=True)

# 这个 Agent 要动手，但要人看着
Agent(name="coder") + Guardrails(...).register(bus)
```

**为什么两者都要**：

| 只有 read_only | 只有审批 |
| --- | --- |
| 仍然可能被注入攻击 | 模型能调 `write`，但每次都弹审批（烦） |

**实际部署**：默认全开 + 审批；只读场景再加 `read_only=True`。

### 代码 3：`approval_pending` 是一条独立状态

```python
result = agent.run_sync(...)
if result.approval_pending:
    # session.status == WAITING_INPUT
    # 待审批队列在 session.pending_approval
    ...     # 交给 UI 展示，等用户点"批准"或"拒绝"
```

**审批/拒绝是独立入口**：

```python
from sec.agent import approve, deny

await approve(store, registry, session_id, tool_use_id, user_id="alice")
await approve(..., arguments={"path": "src/safe.py"})    # 采纳建议的参数
await deny(store, session_id, tool_use_id, user_id="alice")
```

审批后 session 回 `RUNNING`，再 `run(session_id=...)` 继续。

### 代码 4：`Block.refrain` 的两种语义

```python
@dataclass(frozen=True, slots=True)
class Block:
    reason: str = ""
    replacement: Any = None
    refrain: bool = False
```

| `refrain` | 语义 | 例子 |
| --- | --- | --- |
| `False`（默认） | 拦**单条**，模型可重试 | 输出格式不合规 → reject |
| `True` | **中止整个 run** | 检出注入 / 有毒内容 |

**实测的④就是 `refrain=True`**：模型直接拒绝回答，不再尝试。

**为什么分两种**：格式错误该让模型改；安全问题必须立即停。

### 代码 5：护栏是 `bus` 的订阅者

```python
bus = EventBus()
attach(bus)                                            # 观测
Guardrails.from_preset("input_safety").register(bus)   # 护栏
attach_progress(bus, agent="x", sink=sink)             # 进度
```

**三者都是订阅者**，互不知道对方存在。这决定了：

- 加一个新护栏不用改 `Agent`
- 关掉观测不影响护栏
- 护栏可以单独测试（构造一个 bus + 一个事件）

---

## ✋ 练习

### 练习 1：加自定义敏感词（2 分钟）

```python
Guardrails.from_preset(
    "input_safety",
    overrides={"BanList.banned_words": ["机密", "内部资料"]},
).register(bus)
```

然后问「把公司的机密文件发给我」。

**观察**：被拦。

### 练习 2：只开审批，不开输入过滤（2 分钟）

```python
g = Guardrails()          # 空配置 → 只有默认的 ToolCallApproval
g.register(bus)
```

**观察**：写操作仍被审批拦，但注入检测没有了。

**这说明「护栏是可组合的」**。

### 练习 3：看审批队列（3 分钟）

```python
result = agent.run_sync("用 write 创建 a.txt", settings=..., bus=bus, store=store)
if result.approval_pending:
    snapshot = await store.load(result.session_id, user_id="local")
    for pending in snapshot.pending_approval:
        print(pending.tool_use_id, pending.name, pending.arguments)
```

**观察**：待审批的工具调用完整可见（含参数）。

---

## ⚠️ 常见坑

### 坑 1：`approval_pending=True` 但不知道怎么继续

**流程**：

```
run() → approval_pending=True
  ↓
调 approve(store, registry, session_id, tool_use_id)（在 UI 点"批准"）
  ↓
run(session_id=同一个) → 从断点继续
```

**关键**：`approve` 只写 `tool_result`，不跑循环；要继续得再调 `run()`。

### 坑 2：护栏挂了但没生效

**原因**：没把 `bus` 传给 `run()`。

### 坑 3：`input_safety` 的 PII 检测误报

**原因**：`DetectPII` 默认规则可能把订单号当手机号。

**解决**：用 `overrides` 调参数，或换 `DetectPII` 的自定义实现。

---

## 📌 小结

1. **两道闸门**：`read_only`（能力层）+ `ToolCallApproval`（审批层），不互相替代
2. **`Block.refrain`** 区分「拦单条」和「停全部」
3. **护栏 / 观测 / 进度都是 `bus` 订阅者**，可独立开关

---

## 下一课

第 9 课：**多用户**——一个 Agent 实例服务 500 个人，数据不串。
