---
tags: [apps, server, design, agents]
所属模块: apps/server/src/sec_server/agent_registry.py
status: implemented
---

# Agent 供给（builtin + 每用户）

> **⏸ 规划中。** 现状 `AgentRegistry` 是**全局单目录**（`workspace/agents`），所有用户
> 看到同一套 agent；目录为空时回退到 SDK 内置示例（`src/sec/harness/`）。
> 本篇把它升级成「builtin + 每用户」两层。现状实现见 [[SecGoferServer/api]] ② 与
> `src/sec_server/agent_registry.py`。

## 需求

1. **默认 agent 存在**：开箱即用，用户不定义任何东西也能聊。
2. **各用户定义自己的 agent**：互不可见，可增删改。
3. **builtin 内置 SDK、不可修改**。

## 核心模型：分层命名空间 + 优先级合并

```
effective(user) = user_agents(user) ⊙ builtin
                  ↑ 同名时 user 覆盖 builtin          ↑ 只读兜底
```

| 层 | 位置 | 可写 | 可见性 |
| --- | --- | --- | --- |
| `builtin` | SDK（`src/sec/harness/`） | ❌ 只读 | 所有用户 |
| `user` | `workspace/{user_id}/` | ✅ | 仅自己 |

- 同名冲突：**user 覆盖 builtin**（shadow），API 用 `scope` 字段标出，UI 显示「覆盖了内置」。
- 未来要团队级，中间插一层 `org`（目录布局已预留，现在不做）。

## 存储布局

```text
workspace/                    # 默认 ./.agents/（SEC_WORKSPACE 覆盖）
  {user_id}/                  # 每用户一棵自洽 harness 树（handoff 树内自解析）
    code-reviewer/            # 用户 fork 的副本，可改
    my-agent/
    .default                  # 该用户默认 agent 的 id（单行文本，可选）
  procedural/                 # 程序记忆（ProceduralManager 的 root，与 agent 目录并列）
# builtin 不在 workspace，在 SDK 的 src/sec/harness/
```

- `{user_id}` 是任意字符串（非 ASCII、含路径分隔符都可能），**目录名必须编码**（`urllib.parse.quote(user_id, safe="")`），否则有路径穿越风险。
- 系统目录（`procedural/`、预留的 `_*`）与用户目录并列；用户 id 编码后与它们撞名
  （如「procedural」）属已知边界，当前受控环境下接受。
- 保留 harness 的「可进 git / 可 diff / 可分享」价值，**不进 DB**。

## 引用解析：权限边界

现状 `load_all(root)` 有个刻意的不变量——**handoff 目标必须在同一 root**（父级目录
就是权限边界，clone 一个目录不能拿到别处权限）。per-user 后扩展成：

| 引用方向 | 是否允许 |
| --- | --- |
| 用户树内互引 | ✅（自己的 root 内） |
| user → builtin（如 handoff 到 `fixer`） | ✅（fallback 到 builtin） |
| builtin → user | ❌（builtin 自包含） |
| 用户 A → 用户 B | ❌ |

解析顺序 = 自己 root 先、builtin 兜底，builtin 不反向引。与 `knowledge` 的
`public`（人人可引）+ 私有（只自己）语义一致。

## 运行期归属

session 里存的 `agent_id` 按**会话 owner 的**合并视图解析，不是「当前请求的 user」。
session 已按 user 隔离，agent 解析必须跟 session 走，否则拿别人的 session 会解析出
错 agent。

## API / UI

| 端点 | 变化 |
| --- | --- |
| `GET /agents` | 返回当前用户合并视图，item 带 `scope ∈ {builtin, user}` |
| `PUT /agents/{id}` | `builtin` → 403；`user` → 写 `{user}/` 子目录 |
| `POST /agents/{id}/clone` | 把 builtin fork 成用户副本（新增） |
| 默认选中 | 用户可设默认 agent，没设用全局默认 |

## 关键决策

### 决策 1：builtin 内置 SDK、不可修改

上一轮「code-reviewer/fixer 放哪」在这里定案：**留在 `src/sec/harness/`**。

理由：server 的 Dockerfile 只 `COPY src ./src`，builtin 搭 SDK 顺风车进镜像，无需
额外打包步骤；「不可修改」靠「不在 user 目录里 + `PUT` 拒 403」双保险，而不是靠
物理隔离（物理隔离会让 Docker 又要多拷一份内容）。

### 决策 2：shadow 而非报错

同名时 user 覆盖 builtin（不是加载报错）。理由：用户想「重定义 code-reviewer」是
合法需求；报错只会逼他先删 builtin 再建，而 builtin 只读、删不掉——死路。

### 决策 3：引用边界单向

user → builtin 允许，builtin → user 禁止。这是「权限边界」的最小扩展：把
`load_all` 的「同一 root」放宽成「自己 root ∪ builtin」，但保持 builtin 自包含、
用户间隔离。

### 决策 5：目录名编码

`{user_id}` → 目录名用 `urllib.parse.quote(user_id, safe="")` 编码，防止路径穿越
（user_id 由反代注入，不可信）。

### 决策 6：默认 agent 存 `.default` 文件

每用户默认 agent 的选择存 `workspace/{user_id}/.default`（单行 = agent id）。
没这个文件 → 用全局默认（builtin 里指定，或通用 `assistant`）。
理由：跟 harness 一样「可 git」，且不违背「agent 不进 DB」的原则。

## 相关

- [[SecGoferServer/服务总览]]（MOC）
- [[SecGoferServer/api]] ②（agent 目录现状）
- [[evaluation/harness]]（harness 目录规范）
- [[agent/agent]]（Agent 模型）
