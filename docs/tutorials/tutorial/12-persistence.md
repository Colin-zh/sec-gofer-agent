# 第 12 课：Agent 可持久化

> 📁 代码：`tutorial/12-persistence.py`
> ⏱ 15 分钟

## 🎯 目标

把 Agent **存进数据库**，服务重启后能读回来继续跑。

这是「多租户平台」的基础——用户在界面上建 Agent，后台存 DB，重启不丢。

---

## 🔀 存储后端

本课**只把定义序列化成 JSON**，不落库（落库是平台的事）；跑起来时 `run_definition` 会用默认存储。

---

## 📝 代码

```python
from sec import AgentDefinition, DefaultToolResolver, Settings, run_definition
from sec.agent.bindings import AgentBindings, ResourceRef, ToolBinding

# ① 定义：纯声明，不持有函数 / 连接
definition = AgentDefinition(
    id="reader-1",
    name="reader",
    instructions="你需要用工具查看文件后再回答，回答简短。",
    description="一个只读的文件检查助手",
    bindings=AgentBindings(
        tools=(ToolBinding("t1", ResourceRef("builtin", "read"), "read"),),
    ),
)

# ② 存：asdict → JSON（可存进任何 DB 的 TEXT/JSONB 列）
payload = json.dumps(asdict(definition), ensure_ascii=False)

# ③ 读：JSON → 定义
restored = decode(payload)
assert restored == definition

# ④ 跑：定义 → 装配 → 执行
result = await run_definition(
    restored,
    "用 read 看一下 pyproject.toml 的 name 字段",
    settings=settings,
    resolver=DefaultToolResolver(),
    store=SessionStore(),   # 不传会按 .env 建（可能落库）
)
```

实测：

```
① 定义已构造（纯数据）
② 序列化 422 字节
   {"id": "reader-1", "name": "reader", "instructions": "你需要用工具...", ...}
③ 反序列化： reader-1 / reader
   与原定义相等： True

④ 回答： name 字段为 `sec-gofer-agent`。
```

---

## 🔍 逐行讲

### 代码 1：为什么 `Agent` 不能存，`AgentDefinition` 能

```python
import pickle
pickle.dumps(Agent(name="t", tools=(read,)))
# PicklingError: Can't pickle <function read>: it's not the same object
```

**根因**：

```
Agent → tools[0] → executor → _function → Python 函数对象 → 不可序列化
```

`AgentDefinition` 只存**引用**：

```
AgentDefinition
  └── bindings.tools = (ToolBinding("t1", ResourceRef("builtin", "read"), "read"),)
                                ↑ binding_id    ↑ namespace + id    ↑ 模型可见名
```

**全是字符串**。`ResourceRef("builtin", "read")` 就是 `"用注册表里那个叫 read 的内置工具"`。

### 代码 2：`ResourceRef` 的四种 namespace

```python
ResourceRef("builtin", "read")                      # 内置工具
ResourceRef("python", "myapp.tools:review_file")    # 你的代码（module:qualname）
ResourceRef("mcp", "filesystem:read_file")          # MCP server 提供的
ResourceRef("http", "billing:refund")               # 平台注册的 HTTP 工具
```

**为什么需要四种**：

| namespace | 谁定义 | 用途 |
| --- | --- | --- |
| `builtin` | SDK | 通用文件/命令工具 |
| `python` | 你的代码库 | 业务逻辑（要部署） |
| `mcp` | 外部 MCP server | 生态集成 |
| `http` | 平台 DB（纯 JSON） | **用户在界面上创建的工具** |

**`http` 是关键**：它让「用户自定义工具」变成一行 DB 记录，重启后读回来就能用。

### 代码 3：`assemble()` —— 引用 → 实例

```python
assembled = assemble(definition, resolver=DefaultToolResolver())

assembled.registry          # 本次 run 独有的 ToolRegistry
assembled.selected_skills   # 需要预加载正文的技能
assembled.corpora           # 知识库过滤
```

**装配做的事**：

| 定义里的绑定 | 装配后变成 |
| --- | --- |
| `bindings.tools` | `registry`（`ToolRef` → 真实 `Tool`） |
| `bindings.skills` | 自动生成 `load_skill`（`allowed` 白名单） |
| `bindings.knowledge` | `corpora`（检索过滤） |
| `bindings.handoffs` | 待 P4-3 |

### 代码 4：`run_definition()` —— 一条链路跑到底

```python
result = await run_definition(
    restored,                    # 从 DB 读出的定义
    "任务",
    settings=settings,
    resolver=DefaultToolResolver(),
    store=SessionStore(),   # 不传会按 .env 建（可能落库）
    host=HostResources(skills=procedural.skills),   # 可选：技能来源
    memory=memory,                                   # 可选：记忆
    user_id="alice",
)
```

**它内部做的**：

```python
resolved = assemble(definition, resolver=resolver, host=host)

# 定义绑定的技能 → 预加载（仅当宿主提供了 memory.procedural）
if resolved.selected_skills and has_procedural:
    procedural_context = replace(procedural_context, selected_skills=resolved.selected_skills)

# 定义绑定的知识库 → corpora（优先于调用方传的）
return await run(
    settings,
    resolved.registry,
    resolved.instructions,
    task,
    procedural_context=procedural_context,
    corpora=resolved.corpora or corpora,
)
```

**没有它**，你得手工搬 4 个参数：

```python
# ❌ 手工接线
resolved = assemble(definition, resolver=DefaultToolResolver())
result = await run(settings, resolved.registry, resolved.instructions, task)

# ✅ 一个调用
result = await run_definition(definition, task, settings=..., resolver=...)
```

### 代码 5：完整的持久化闭环

```
① 平台界面：用户建 Agent（选工具、技能、知识库）
     ↓
② AgentDefinition（纯数据）→ asdict → JSON
     ↓ 存 DB
③ 服务重启
     ↓ 从 DB 读
④ JSON → AgentDefinition
     ↓ run_definition()
⑤ assemble()（引用 → 实例）
     ↓
⑥ run()（模型 ↔ 工具循环）
     ↓
⑦ RunResult
```

**这就是「服务重启不丢」的完整链条。**

---

## ✋ 练习

### 练习 1：验证「存了能读回来」（2 分钟）

```python
payload = encode(definition)
restored = decode(payload)
print(restored == definition)      # True
```

**观察**：`frozen=True` 的 dataclass 按值比较 → 相等。

### 练习 2：加一个技能绑定（3 分钟）

```python
from sec.agent.bindings import SkillBinding

bindings=AgentBindings(
    tools=(ToolBinding("t1", ResourceRef("builtin", "read"), "read"),),
    skills=(
        SkillBinding("s1", ResourceRef("skill", "code-review"), "code-review", load_mode="preload"),
    ),
)
```

然后 `run_definition(..., host=HostResources(skills=procedural.skills))`。

**观察**：技能正文自动预注入（`load_mode="preload"`）。

### 练习 3：故意用闭包工具（3 分钟）

```python
def make_tool():
    @tool(read_only=True)
    def closure_tool(x: str) -> str:
        return x
    return closure_tool

# 这个工具无法被持久化（闭包不可 pickle）
```

**观察**：`Agent(tools=(closure_tool,))` 能跑，但**无法从定义重建**。

**这就是为什么 `AgentDefinition` 只支持 `python`（模块级函数）而不是任意函数。**

---

## ⚠️ 常见坑

### 坑 1：`python` namespace 的引用断了

```
ResourceRef("python", "myapp.tools:review_file")
```

**要求**：

| 条件 | 说明 |
| --- | --- |
| 模块可 import | `myapp.tools` 在 `sys.path` 里 |
| 属性是 `Tool` | 用 `@tool` 装饰过 |
| 模块级 | 不能是闭包 / lambda |

**改包名 = 所有引用失效**。生产要监控「定义里的 ref 是否都能解析」。

### 坑 2：`AgentId` 需要显式包装

```python
from sec.agent.definition import AgentId

# ✅ 正确
AgentDefinition(id=AgentId("reader-1"), name="reader", instructions="x")

# ❌ pyright 报错（Literal 不能赋给 NewType）
AgentDefinition(id="reader-1", name="reader", instructions="x")
```

**为什么**：`AgentId = NewType("AgentId", str)` 让「Agent 的 id」和「随便一个字符串」
在类型上区分开。

### 坑 3：反序列化要自己写

`asdict()` 只做**单向**（dataclass → dict）。反向要自己写：

```python
def decode(payload: str) -> AgentDefinition:
    data = json.loads(payload)
    tools = tuple(
        ToolBinding(
            t["binding_id"],
            ResourceRef(t["ref"]["namespace"], t["ref"]["resource_id"]),
            t["alias"],
        )
        for t in data["bindings"]["tools"]
    )
    return AgentDefinition(
        id=AgentId(data["id"]),
        name=data["name"],
        instructions=data["instructions"],
        bindings=AgentBindings(tools=tools),
        schema_version=data["schema_version"],
    )
```

**生产建议**：平台自己维护正式编解码（带 `schema_version` 迁移）。

---

## 📌 小结

1. **`Agent` 不可序列化（含函数）；`AgentDefinition` 可（全是引用）**
2. **`ResourceRef` 四种 namespace**：`builtin` / `python` / `mcp` / `http`
3. **`run_definition()` = 装配 + 执行一条链路**，不用手工搬参数
4. **闭包工具无法持久化**——用模块级函数

---

## 恭喜：12 课全部完成

你现在应该能：

| 能力 | 课程 |
| --- | --- |
| 写一个能跑的 Agent | 1-3 |
| 让它记得住 | 4-7 |
| 敢给用户用 | 8-10 |
| 能运维、能重启 | 11-12 |

**下一步建议**：回到 [[Sec-Gofer-Agent架构]] 看整体设计，或者读 `docs/notes/SecGoferAgent/` 下的组件文档深入某一层。
