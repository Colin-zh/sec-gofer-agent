---
tags: [apps, web, design, trace]
所属模块: apps/web/src/pages/trace.tsx
status: implemented
---

# 执行 Trace 页

> **一个 run 的可观测视图**：左栏 span 树、右栏四类详情。
> 列表接口是 `GET /api/traces?session_id=`，落库在 [[trace_store]]。

## 职责边界

| 做 | 不做 |
| --- | --- |
| 展示 SDK 已落库的 span 树、耗时、IO、指标 | **不重新装配 span 树**（父子关系来自 `parent_id`） |
| 按 `kind` 上色、筛选、折叠 | **不自己算耗时/成本**（都从 attrs 读） |
| 打分 / 评论（`scores` / `comments` 表） | **不做评分体系**（那是 `evaluation/` 的事，这里只接手写标注） |

**核心原则**：**前端只做展示**。所有语义（父子、耗时、状态、分类）都来自 SDK 的
`Span`（`sec.observability.tracing`）。SDK 加一种 `kind`，前端只加一行颜色映射。

## 布局

```
执行 Trace · 《会话名》                                [刷新]
runs 1 · p50 3.7m · p95 3.7m · 错误率 0.0% · tokens 4.6M
────────────────────────────────────────────────────────────
[筛选：run id / 时间 / 正常·已修正·出错，或 span 名字 / kind]
────────────────────────────────────────────────────────────
Runs 1 · Spans 22   [run][turn][llm][tool][retrieve][guardrail][maintenance]  [收起]
┌─ 左 50% ──────────────────┬─ 右 50% ──────────────────────┐
│ ▣ run                     │ [Preview][Attributes][Scores][Log View] │
│   ↻ turn #1               │                    [Formatted|JSON] │
│     ⌕ retrieve memory     │ INPUT                            │
│     ✦ memory.gate         │ OUTPUT                           │
└───────────────────────────┴──────────────────────────────────┘
```

**两栏**（不是三栏）：run 切换在**顶部横向筛选**里，不占独立一栏 —— 和 Langfuse 一致
（它的 trace 切换在页面外）。

## 四个 tab 的定位

按「**你要回答什么问题**」分，不是按「数据存在哪」。

| tab | 回答的问题 | 作用域 | 内容 |
| --- | --- | --- | --- |
| **Preview** | 收到了什么、给出了什么？ | 选中 span | IO（按 kind 分形态，见下） |
| **Attributes** | 花了多少 token / 多快？ | 选中 span | **量化指标键值表**（**排除 IO**） |
| **Scores** | 这次调用好不好？ | span + run | 打分（数值/布尔/分类）+ 评论 |
| **Log View** | 整个 run 按时间发生了什么？ | **整个 run** | 逐行文本，可复制 |

### Preview 按 kind 分形态

**这是这个页面最容易做错的地方** —— 不同 kind 的「输入输出」形态完全不同：

| kind | Input | Output |
| --- | --- | --- |
| `llm` | `attrs.input`（`[role]\n正文` 序列）→ **对话气泡**（`ChatPreview` 解析 `[role]`） | `attrs.output` |
| `tool` | `attrs.args` → **键值表**（每个参数一行，比折叠 JSON 好扫） | `attrs.result` → `<pre>`（工具结果是日志，不是消息） |
| `guardrail` | `attrs.input`（被校验的原文） | `attrs.text`（修正后）→ **并排对比**（上下堆着看不出改了什么） |
| `retrieve` | `attrs.query`（检索词） | 命中的 `attrs.hit_docs` / `hit_scores` → **markdown 表格** |
| `run` | `attrs.input`（用户输入）+ 额外一块 `System`（`attrs.system`） | `attrs.output`（最终模型输出） |
| `maintenance` / `custom` | **没有 IO 概念** → 显示 `attrs` 的**参数表** | 同左 |
| `embedding` | `attrs.preview`（要嵌的文本，截断 120 字） | `${attrs.dims} 维 · 原文 ${attrs.chars} 字` |

**`embedding` 的特例**：它的 `kind` 是 `maintenance`（颜色归维护阶段），但有真正的
IO —— 所以判断用 **`span.name.startsWith("embedding")`** 而不是 `kind`。

### Attributes 为什么不是「完整 attrs 的 JSON 树」

原来的实现是把 `span.attrs` 整个丢进 `JsonTree`。问题：**`attrs` 里就装着
`input` / `output`（几十 KB 文本）** —— 和 Preview 完全重复，还更难读，真正有用的
`ttft_ms` / `cache_read_tokens` / `cost_usd` 被埋在底下。

现在：**只列量化指标**（`ATTR_LABELS` 登记过的），IO 字段显式排除（`IO_KEYS`），
未登记的字段落进底部「其他字段（N）」折叠。

`run` 节点的指标**从子 span 聚合**（总 tokens / 总成本 / 失败 span 数 / kind 构成）——
它自己的 attrs 只有 input/system/output。

## kind 归类标准

按「**在 run 生命周期的哪个位置**」分，不是按「谁产生的」。

| 类别 | 什么时候发生 | kind |
| --- | --- | --- |
| **agent 主干** | 模型 ↔ 工具循环 | `run` / `turn` / `llm` / `tool` |
| **上下文增强** | 进模型**之前** | `retrieve` |
| **内容管控** | 进/出模型**那一刻** | `guardrail` |
| **事后加工** | `turn_end` **之后**（记忆/技能维护） | `maintenance` |
| **业务自定义** | 用户代码 `span()` 默认 | `custom` |

这样颜色在同一行上读起来是一段时间顺序：
`retrieve → llm → tool → llm → guardrail → maintenance`。

**`maintenance` 是后加的**：之前 `span()` 写死 `kind="custom"`，导致一次维护里
**9 个 span（`maintenance · memory` / `git.*` / `embedding`）全是同一个灰色**，
看不出结构。

### `embedding` 归 `maintenance` 是「有意的近似」

| 出现场景 | 父 span | 归 maintenance 合适吗 |
| --- | --- | --- |
| 记忆**写入**（沉淀事实/技能） | `maintenance` | ✅ |
| 记忆/知识**检索** | `retrieve` 内部 | ⚠️ 有点误导，但被 retrieve 包着能看出上下文 |

**讨论过三个方案**：

| | 检索时的 embedding | 维护时的 embedding | 筛选器 | 改动量 |
| --- | --- | --- | --- | --- |
| **A（采用）** | 挂 maintenance 色条 | 挂 maintenance 色条 | 7 个 | 0 |
| B | 独立 `embedding` kind | 同 | **8 个（一行放不下）** | 小 |
| C | 不打点（retrieve 已含） | 保留 | 7 个 | 中（要加 `track` 参数） |

**选 A**：维护时的 embedding 占绝大多数（一次 7 个），检索只 1 次；单独开 kind
的收益不抵筛选器的拥挤成本。

## 双轴时间线

**run 行**和**span 行**用的是**两套比例**，刻意不对齐：

```
run1  ████████████████████░░░░░░░░░░░░░░░░   0 ~ 47%   ← 全局轴，按时长累加，首尾相接
run2  ░░░░░░░░░░░░░░░░░░░░████████████████  48 ~ 100%
```

```
run1 内部
  ↻ turn #1     ████████            ← 各自 run 的 100% 轴
  ✦ memory.gate ████
```

- **run 的条**回答「这几轮谁先谁后、各占多少」→ 用全局轴，**run 之间首尾相接**
  （一个 run 的结束位置就是下一个的开始位置，**用户思考的空档不占宽度**）
- **span 的条**回答「这一轮里谁慢」→ 用**该 run 自己的 100% 轴**

**如果统一用全局轴**：run 之间隔 1 小时的话，几秒的 span 会被压成一条线。
**如果统一用 100% 轴**：run 之间的先后顺序完全看不出。

## 关键实现细节

### ① 时间线必须「绝对定位到右侧固定边界」

```css
.tn-gauge { position: absolute; right: 62px; width: 42%; }
```

放流里的话，起点会跟着**缩进深度**和**名字长短**漂（实测 6 行差 40px）——
因为 `rails` 宽度 = `(depth+1) × 18px`。

### ② 第二行要「相对 `.tn` 全宽」

```tsx
<span className="tn-subline" style={{ paddingLeft: `${(depth + 1) * 18 + 33}px` }}>
  <span className="tn-sub">小字</span>
  <span className="tn-gauge">时间线</span>
</span>
```

`subline` 用 `position: absolute; left: 0; right: 0` → 宽度 == `.tn` 全宽。
**放 `.tn-body` 里的话**：`gauge` 的 `42%`（相对 `.tn`）和文字的让位（相对 `body`）
基准不同 → **层级越深，文字越容易钻到时间线下面**（实测）。

### ③ 多 run 合并必须给 id 加前缀

不同 run 的 span path 都是 `run` / `run/turn-1` → 直接合并**撞 React key**：

```ts
span: { ...item.span, id: `${body.id}:${item.span.id}`, parent_id: ... }
```

### ④ 筛选：run「高亮」、span「真过滤」

- **run**：全部显示（它是导航，清空了就没法切），命中的加左侧标记
- **span**：真的过滤，但**保留命中节点的父链**（否则层级断了）
- **kind 多选**：只按 kind 隐藏时**不保留父链**（用户就是想把这类全藏掉）

## 未实现

- **评论从 `Scores` tab 拆出来**（按 Langfuse 应该是 `Comment` 按钮的弹层）
- **`retrieve` 的「检索耗时」细分**：现在只有一个总耗时，不知道向量检索 / BM25 / 融合各占多少
- **跨 run 对比**（两个 run 的 span 并排）
- **trace 的实时刷新**（现在要手动点刷新；run 结束后不会自动拉）

## 对应实现

| 概念 | 代码 |
| --- | --- |
| 页面骨架 / 两栏 / 筛选 | `apps/web/src/pages/trace.tsx` |
| span 树（连接线 / 折叠 / 时间线） | `apps/web/src/components/trace/SpanTree.tsx` |
| 时间线扁平化（`start_ms` 偏移） | `apps/web/src/components/trace/SpanWaterfall.tsx` 的 `flattenSpans` |
| 对话气泡（`[role]` 解析 + 代码块） | `apps/web/src/components/trace/ChatPreview.tsx` |
| JSON 折叠树 | `apps/web/src/components/trace/JsonTree.tsx` |
| 打分 / 评论面板 | `apps/web/src/components/trace/ScoresPanel.tsx` |
| 后端落库 / 查询 / 聚合 | `apps/server/src/sec_server/trace_store.py` |
| span 产生（`kind` / `attrs`） | `src/sec/observability/tracing.py` |
| 自定义 `span()` 打点 | `src/sec/observability/tracing.py` 的 `span()` / `_Span` |
