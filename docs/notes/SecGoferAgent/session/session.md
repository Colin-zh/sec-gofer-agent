---
tags: [session, design]
所属模块: src/sec/session/session.py
status: current implementation; target Session/Run boundary documented
---

# 会话设计

> 对应当前源码：`src/sec/session/session.py`（P2 实现）。目标职责仍是 Session 原始历史，非 Run 执行控制或完整检查点。
> 精华版：只记决策与关键机制。

## 职责（先看这个）

**Session = 跨运行复用的原始交互树**：消息组成树（每条有 `id + parent_id`），`active_leaf` 指向当前历史分支。一次 Run 的执行控制、动作日志和恢复位置属于不同对象。

本页代码块记录当前接口形态；`session.append()` 仅修改内存对象，loop / 调用方再委托 `SessionStore` 持久化。当前每次 `run()` 入口的生命周期是历史实现行为，目标 durable Run 与 attempt 由 [[storage/run_store]] 说明。

```python
session = Session(id="s1")
session.append(message)                       # 沿当前分支追加一条（实时建树：每条落盘）
history = session.history()          # 给模型：firstKeptEntryId 跳过旧消息 + summary 重排
full = session.full_history()        # 给客户：完整链剔除 system + summary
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
    first_kept_id: str | None = None  # summary 节点专用：保留起点（firstKeptEntryId）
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

    def history(self) -> list[AnyMessage]: ...   # 给模型：firstKeptEntryId 跳过旧消息 + summary 重排
    def full_history(self) -> list[AnyMessage]: ...  # 给客户：完整链剔除 system + summary
    def append(self, message, parent_id=None) -> SessionEntry: ...  # 单条追加（实时建树）
    def fork(self, parent_id) -> None: ...   # 切 active_leaf 到历史节点（新分支）
    def clone(self, new_id) -> Session: ...  # 复制到新会话
```

### 3. 与 storage 的分工

| | Session（内存态） | SessionStore（持久化） |
| --- | --- | --- |
| 作用 | 运行时快速读写、分支 | 落盘、跨实例共享 |
| 生命周期 | 一次运行内 | 跨运行、跨实例 |

**模式（实时建树）**：loop 每条消息 `session.append`（内存）+ `store.append`（落盘），失败不丢；给模型时 `history()` 从树重建。

## 核心机制（技术要点）

### 当前边界：会话历史可恢复，不等于任意位置的 checkpoint

当前实时建树可恢复崩溃前已保存的消息历史，并用 `active_leaf_id` 表示历史分支位置：

| 会话历史恢复需要的 | 当前树提供 |
| --- | --- |
| 崩溃前有什么消息 | messages 表（每条 append 就 INSERT） |
| 当前历史分支位置 | active_leaf_id |
| 旧状态是否记录为失败 | status = FAILED（仅表示 Session 兼容状态） |

当前有限续跑 = 加载树 + 检测旧状态 + `resume_turn`（跳过重复 user，重新调模型）。这只恢复消息上下文，不表示工具副作用、活动 Agent、Manifest 或任意执行 step 已得到一致恢复。

**当前选择 append-only 消息树的原因**：

| 方案 | 做法 | 成本 | 问题 |
| --- | --- | --- | --- |
| A. 独立全量快照 | 每步序列化整个消息列表 | O(N²) | 列表越来越长，越到后面越贵 |
| B. 独立增量快照 | 每次只存新增，恢复时叠加 | O(N) | 要管快照链，实现复杂 |
| C. **实时建树** | 每条消息 append 落盘 | O(N) | ✅ 简单 |

`parent_id` 链可回溯消息历史，但不包含树外执行状态。目标架构由 Checkpoint 保存可序列化的运行控制位置，并引用 Run 版本与 Session 历史 cursor；Run 动作另有 durable 状态和未知结果处理，见 [[storage/checkpoint_store]] 与 [[storage/run_store]]。

**当前简化续跑的边界**：它假设需要恢复的模型上下文能从消息历史重建。目标 Runtime 还需持久化树外执行状态（working memory、活动 Agent、动作与预算），因此单独建立 RunState 与 Checkpoint；不能把当前历史树描述为涵盖所有状态。

### 为什么不用 git 做存储（借鉴思想，不复用实现）

会话树和 git 的 commit 树很像（parent 链 = commit 链、fork = branch、summary = squash、append-only = 不可变历史），但**存储不用 git**：

| 区别 | git | 会话树 |
| --- | --- | --- |
| 节点存什么 | 文件快照（tree/blob） | 一条消息 |
| 访问模式 | 低频快照（写完代码才 commit） | 高频 append（每条消息一次 INSERT） |
| 查询需求 | git log / grep（有限） | SQL 查询（按 session/角色/时间过滤） |
| 每次开销 | 算 tree hash、存 blob 对象 | 一条 SQL INSERT |

**借鉴的是「思想」，复用数据库实现**：

| git 思想 | 我们的实现 |
| --- | --- |
| commit 链（parent 指针） | 消息节点 `parent_id` 链 |
| HEAD（当前分支头） | `active_leaf_id` |
| branch（开分支） | `fork`（切 active_leaf） |
| squash（合并 commit） | `summary`（firstKeptEntryId） |
| 不可变历史（append-only） | 树只增不改 |

这些思想用数据库的 `parent_id` + `active_leaf_id` 两个字段就实现了，无需 git 的对象存储系统。

**文件版本与消息存储的分工**（对齐 sleuth）：

- 消息（对话内容）→ 数据库（高频 append + SQL 查询）
- 文件（代码改动回滚）→ git（tree hash 快照，sleuth 的 snapshot）

### 目标 Session / Run / Checkpoint 分工（尚未实现）

Session 保存原始交互与分支；Run 保存一次执行的状态、Manifest、动作及 fencing 版本；Checkpoint 保存可恢复的控制状态并校验 Run 版本和 Session cursor。检查点引用不使这些分开写入自动原子。执行恢复需重新获取租约、核实权限与资源版本；动作结果 `outcome_unknown` 时禁止盲目重放非幂等副作用。

两者各司其职：会话消息是「消息序列」，用数据库；文件改动是「版本管理」，用 git。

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

### 决策 4：summary 节点拓扑用「firstKeptEntryId」（对齐 pi，squash 式）

| 方案 | 做法 | 历史 | 完整历史展现 | 回溯 |
| --- | --- | --- | --- | --- |
| A1. 复制近期 | summary + 近期消息复制成新分支 | 保留 | 旧分支在 | 简单 |
| A2. 重接 parent | 改 cut 点 entry 的 parent=summary | **改写**（m3.parent 被改） | **侧枝丢失** | 零改动 |
| B. firstKeptEntryId | summary 末尾追加 + 标记保留起点 | 保留（parent 永不变） | 线性链全在 | 需重排跳过 |

**选择 B**。三条理由：
1. **历史不可变**（parent 永不改，对齐 git squash 最佳实践）
2. **完整历史天然保留**（线性链，客服回看不丢；A2 的侧枝会丢）
3. **对齐 pi**（CompactionEntry + firstKeptEntryId）

拓扑（线性链）：`root → ... → 旧消息 → cut → 近期 → summary(firstKeptEntryId=cut)`。
- `history()`（给模型）：跳过 firstKeptEntryId 之前的旧消息，返回 `[system, summary, 近期]`
- 完整历史（给客户）：从 root 沿链遍历，旧消息全在

### 决策 5：fork = 切换 active_leaf；clone = 复制 entries 到新会话

| 操作 | 语义 | 树操作 | 持久化 |
| --- | --- | --- | --- |
| **fork** | 从历史某点开新分支 | `active_leaf_id` 切换到历史节点 | update_active_leaf |
| **clone** | 复制会话到新 id（隔离） | entries 复制到新 Session | create_session + append 全部 |

```
fork(parent_id)：root → m1 → m2 → m3 → m4(leaf)
                    ↦ active_leaf 切到 m2 → 后续 append 从 m2 续（新分支）

clone(new_id)：复制 entries 到新会话（active_leaf 不变），新会话独立继续
```

**关键**：fork 只改 `active_leaf_id`（决策 2 已述），不动历史节点；clone 是「复制」，原会话不受影响。

## turn 边界读取与更新契约

**已有能力**：Session 可跨 run 恢复，entries/parent_id/active_leaf 表示分支，message 保留角色、工具块与 assistant.stop_reason。collect(False) 返回带节点 ID 的原始路径；full_history() 返回无节点 ID 的消息列表；压缩不删除原始 parent 链。

**职责边界**：append/fork/clone 只修改内存，落盘由 SessionStore/调用方完成。当前 fork 已实现且返回 None；clone 已实现为字典复制。树可恢复消息位置，但并不自动保存所有审批/工具执行状态或保证副作用只执行一次。

**配合契约**：核心设计见 [[记忆总览#决策 5：怎样记录已经整理的来源（已确认）]]。复用 message.metadata 和已有 entry ID，collect(False) 保留原文；不自动学习事实或改变整理状态。

| 接口 | 行为 |
| --- | --- |
| start_turn(text) → SessionEntry | 追加带框架起点标记的任务 user，调用方负责首次持久化 |
| turn_end_entry(start_id) → SessionEntry | 校验当前路径未完整起点及正常最终 assistant，返回替换节点，不修改内存 |
| complete_turns() → tuple[tuple[SessionEntry, ...], ...] | 返回当前原始分支完整 turn 的来源节点，剔除 system/summary，保留 entry ID |
| pending_turn_start() → SessionEntry \| None | 返回最后一个未完整任务起点 |
| unconsolidated_turns(scope) → tuple[tuple[SessionEntry, ...], ...] | 校验非空用户 scope，跳过成功覆盖，返回待处理完整 turn |

非法框架 metadata 或跨任务结束引用抛 ValueError。后续新任务可以替代尚未完成的任务，但不能让结束标记跨越它。结束标记存储成功后才替换 frozen 节点，避免污染 clone 共享的旧对象。

结束标记允许 consolidated（严格 bool）及 scope（非空 str）；维护成功后写 consolidated=true 与用户 scope。读取不同 scope 的已绑定来源明确报错，不重复将同一来源学习给另一用户。

## clone 的现有持久化约束

当前 clone 保留节点 ID，MessageRow.id 是全局主键，因此不能将原 ID 全量写入另一 SQL 会话并宣称已支持持久 clone。身份重映射和整理进度继承不在当前实现边界内；相关约束统一归 [[记忆总览#决策 8：分支与作用域（已确认用户共享）]]，不在此另列待确认项。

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

## 对应实现

> `src/sec/session/session.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 25 | `class Session` | 一次 Agent 运行的会话树。 |

## 相关

- [[state]]（会话状态机，run 级）
- [[session_store]]（持久化，每条 append 落盘 + active_leaf）
- [[message]]（树节点内容）
- [[runner]]（运行前恢复、运行后保存）
- [[会话总览]]
- [[session/turns]]
- [[storage/run_store]]
- [[storage/checkpoint_store]]
- [[会话总览]]
