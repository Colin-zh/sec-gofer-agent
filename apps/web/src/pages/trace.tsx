/** 执行 Trace —— **单个会话**的 run 视图（对齐 Langfuse 的 session 页）。
 *
 *   标题（会话名）+ session 级统计
 *   一个筛选框（run id / 时间 / 状态 ←→ span 名字 / kind）
 *   左：run 列表   中：span 树（折叠 + 对齐的时间线）   右：Preview/Attributes/Log
 *
 * 会话来源：`?session=<id>` 优先，其次 localStorage 里「最后打开的会话」。
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type {
  SessionDetail,
  SpanOut,
  TraceDetail,
  TraceOut,
  TraceStats,
} from "../api/types";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { Icon } from "../components/Icon";
import { IconButton } from "../components/IconButton";
import { Panel } from "../components/Panel";
import { ChatPreview } from "../components/trace/ChatPreview";
import { JsonTree } from "../components/trace/JsonTree";
import { ScoresPanel } from "../components/trace/ScoresPanel";
import { SpanTree, type RunBlock } from "../components/trace/SpanTree";
import { flattenSpans, formatMs, reparentSubruns } from "../components/trace/SpanWaterfall";
import { formatTokens } from "../components/trace/TraceParts";
import { lastSession, rememberSession } from "../ui/last_session";

/** `scores` 是**预留**（后续接标注/评分），现在显示「即将支持」。 */
type RightTab = "preview" | "attributes" | "scores" | "log";

/** 选中态用的 key：`{runId}:{spanPath}` —— 多个 run 的 span id 会重复。 */
function spanKey(body: TraceDetail, spanId: string): string {
  return `${body.id}:${spanId}`;
}

export function TracePage() {
  const [params] = useSearchParams();
  const sessionId = params.get("session") ?? lastSession();
  const [runs, setRuns] = useState<TraceOut[]>([]);
  const [stats, setStats] = useState<TraceStats | null>(null);
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  /** **所有** run 的详情（合并展示在左栏，不再单独选一个） */
  const [traces, setTraces] = useState<TraceDetail[]>([]);
  /** 折叠状态提到这里 —— 左栏头部的「展开/收起」按钮要改它 */
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  /** kind 多选筛选（空集 = 不过滤，全显示） */
  const [hiddenKinds, setHiddenKinds] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<RightTab>("preview");
  const [raw, setRaw] = useState(false);
  const [query, setQuery] = useState("");
  /** 从头部 `Annotate` / `Comment` 进来时聚焦对应表单 */
  const [focus, setFocus] = useState<"score" | "comment" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    if (!sessionId) {
      setRuns([]);
      return;
    }
    try {
      const [list, cards] = await Promise.all([
        api.listTraces({ sessionId, limit: 100 }),
        api.traceStats({ sessionId }),
      ]);
      setRuns(list.items);
      setStats(cards);
      // **一次拉全部 run 的 span 树**（最多 20 个，够看）
      const bodies = await Promise.all(
        list.items.slice(0, 20).map((run) => api.getTrace(run.id)),
      );
      setTraces(bodies);
      const firstSpan = bodies[0]?.spans[0];
      setSelected(firstSpan ? spanKey(bodies[0]!, firstSpan.id) : null);
      setDetail(await api.getSession(sessionId).catch(() => null));
      setError(null);
    } catch (exc) {
      setError(String(exc));
    }
  }, [sessionId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  // **顶栏的 ← 依赖它**：`BackToChatButton` 读 `lastSession()`，
  // 直接打开 `/trace?session=A`（没经过 A 的对话页）时，不写这一下
  // 返回按钮会回到「上次看的那个会话」而不是当前这个。
  useEffect(() => {
    if (sessionId) rememberSession(sessionId);
  }, [sessionId]);

  /** 每个 run 一块：**id 加 run 前缀**，否则不同 run 的 `run` / `run/turn-1` 会撞 key。 */
  const blocks: RunBlock[] = useMemo(() => {
    // **按时间正序**：列表接口是倒序（最新在前），树里从上到下应该是时间先后。
    const ordered = [...traces].sort((a, b) => a.started_at - b.started_at);

    // run 之间**首尾相接**（用「相对时间」不用真实时钟）：一个 run 结束的位置
    // 就是下一个 run 开始的位置，中间的用户思考时间不占宽度。
    const durations = ordered.map((body) => {
      const end = body.ended_at ?? Date.now() / 1000;
      const runMs = (end - body.started_at) * 1000;
      // **兑底**：老 trace 的 `ended_at` 可能是 `started_at`（root 时长没写上），
      // 但 spans 有真实时长。此时若拿 `runMs=0` 当比例尺，`runTotalMs=1ms`，
      // 所有 span 的 left/width 全被 clamp 成 100% —— timeline 满格（实测）。
      // 用 spans 的最晚结束时间当比例尺，把这类数据拉回正常比例。
      const spanEnd = body.spans.reduce(
        (max, span) =>
          Math.max(max, ((span.ended_at ?? span.started_at) - body.started_at) * 1000),
        0,
      );
      return Math.max(1, runMs, spanEnd);
    });
    const totalMs = Math.max(1, durations.reduce((sum, ms) => sum + ms, 0));

    let cursor = 0;

    return ordered.map((body, index) => {
      const runStart = cursor;
      cursor += durations[index] ?? 0;
      const run = runs.find((item) => item.id === body.id);
      const flat = flattenSpans(reparentSubruns(body.spans), body.started_at).map((item) => ({
        ...item,
        span: {
          ...item.span,
          id: `${body.id}:${item.span.id}`,
          parent_id: item.span.parent_id
            ? `${body.id}:${item.span.parent_id}`
            : null,
        },
      }));
      return {
        runId: body.id,
        status: run?.status ?? "ok",
        metrics: run
          ? `${formatTokens(run.input_tokens)} in / ${formatTokens(
              run.output_tokens,
            )} out · cache ${formatTokens(cacheOf(body))}`
          : "",
        flat,
        runStartPct: (runStart / totalMs) * 100,
        runWidthPct: ((durations[index] ?? 0) / totalMs) * 100,
        runTotalMs: durations[index] ?? 0,
      };
    });
  }, [traces, runs]);

  const currentSpan: SpanOut | null = useMemo(() => {
    for (const body of traces) {
      const found = body.spans.find((span) => spanKey(body, span.id) === selected);
      if (found) return found;
    }
    return null;
  }, [traces, selected]);
  /** 选中 span 所属的那个 run（详情面板要用它的 metrics） */
  const currentTrace = useMemo(
    () => traces.find((body) => body.spans.some((span) => spanKey(body, span.id) === selected)) ?? traces[0] ?? null,
    [traces, selected],
  );

  const needle = query.trim().toLowerCase();
  /** 当前是否有折叠 → 决定切换按钮的朝向 */
  const hasCollapsed = collapsed.size > 0;

  /** **固定 7 个常驻**（不随数据增减跳动，位置稳定才好形成肌肉记忆）。
      显示名缩写一下，7 个才排得进一行（全名放 tooltip）。 */
  /** **7 个常驻**（`custom` 只在自己有数据时出现 —— 它是用户业务打点，
      平时没有，常驻一个空项只会占位置）。**全名**，靠固定宽度对齐。 */
  const ALL_KINDS: [string, string][] = [
    ["run", "run"],
    ["turn", "turn"],
    ["llm", "llm"],
    ["tool", "tool"],
    ["retrieve", "retrieve"],
    ["guardrail", "guardrail"],
    ["maintenance", "maintenance"],
  ];

  /** 筛选：每个 run 内部按 span 名字/kind 过滤，**保留命中节点的父链**。 */
  const visibleBlocks: RunBlock[] = useMemo(() => {
    const keepKind = (kind: string) => !hiddenKinds.has(kind);
    if (!needle && hiddenKinds.size === 0) return blocks;
    if (!needle) {
      // 只按 kind 隐藏：不保留父链（用户就是想把这类节点全藏掉）
      return blocks.map((block) => ({
        ...block,
        flat: block.flat.filter((item) => keepKind(item.span.kind)),
      }));
    }
    return blocks.map((block) => {
      const byId = new Map(block.flat.map((item) => [item.span.id, item]));
      const keep = new Set<string>();
      for (const item of block.flat) {
        if (
          keepKind(item.span.kind) &&
          (item.span.name.toLowerCase().includes(needle) ||
            item.span.kind.toLowerCase().includes(needle))
        ) {
          keep.add(item.span.id);
          let parent = item.span.parent_id;
          while (parent) {
            keep.add(parent);
            parent = byId.get(parent)?.span.parent_id ?? null;
          }
        }
      }
      return { ...block, flat: block.flat.filter((item) => keep.has(item.span.id)) };
    });
  }, [blocks, needle, hiddenKinds]);

  const title = detail?.display_name || "当前会话";

  return (
    <Panel
      title={`执行 Trace · ${title}`}
      icon="trace"
      subtitle={
        stats
          ? `runs ${stats.runs} · p50 ${stats.p50_ms ? formatMs(stats.p50_ms) : "—"} · p95 ${
              stats.p95_ms ? formatMs(stats.p95_ms) : "—"
            } · 错误率 ${(stats.error_rate * 100).toFixed(1)}% · tokens ${formatTokens(
              stats.input_tokens + stats.output_tokens,
            )}`
          : "还没有 run"
      }
      actions={
        <IconButton icon="reload" title="刷新" onClick={() => void reload()} />
      }
    >
      {!sessionId ? (
        <p className="panel-hint">
          还没有打开的会话。先去<Link to="/chat/new">新对话</Link>发一条消息。
        </p>
      ) : (
        <>
          {/* 一个筛选框，两边各判各的 */}
          <div className="trace-filterbar">
            <input
              type="search"
              placeholder="筛选：run id / 时间 / 正常·已修正·出错，或 span 名字 / kind"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </div>

          {error && <p className="panel-error">{error}</p>}

          <div className="trace-cols">
            {/* ── 左：span 树 ── */}
            <section className="trace-left">
              <div className="trace-left-head">
                <span>
                  Runs {blocks.length} · Spans{" "}
                  {needle
                    ? `${visibleBlocks.reduce((n, b) => n + b.flat.length, 0)} / ${blocks.reduce(
                        (n, b) => n + b.flat.length,
                        0,
                      )}`
                    : blocks.reduce((n, b) => n + b.flat.length, 0)}
                </span>
                <span className="spacer" />
                {/* **一个按钮切换**，朝向表示「点下去会做什么」：
                    全展开（展开态）→ 箭头**朝下**；
                    有折叠（收起态）→ 箭头**朝左**。 */}
                <button
                  type="button"
                  className="tree-toggle"
                  title={hasCollapsed ? "全部展开" : "全部收起"}
                  onClick={() => {
                    if (hasCollapsed) {
                      setCollapsed(new Set());
                      return;
                    }
                    // 只收起前两层的容器节点（叶子收起没意义）
                    setCollapsed(
                      new Set(
                        blocks.flatMap((block) =>
                          block.flat
                            .filter(
                              (item) => item.span.kind !== "tool" && item.depth < 2,
                            )
                            .map((item) => item.span.id),
                        ),
                      ),
                    );
                  }}
                >
                  <Icon
                    name="collapse"
                    size={13}
                    className={hasCollapsed ? "collapse-icon left" : "collapse-icon"}
                  />
                </button>
                {/* kind 多选筛选：色点 + 名字，点一下隐藏该类型 */}
                <span className="kind-filter">
                  {[
                    ...ALL_KINDS,
                    ...(blocks.some((b) =>
                      b.flat.some((i) => i.span.kind === "custom"),
                    )
                      ? ([["custom", "custom"]] as [string, string][])
                      : []),
                  ].map(([kind, label]) => {
                    const off = hiddenKinds.has(kind);
                    const count = blocks.reduce(
                      (n, b) => n + b.flat.filter((i) => i.span.kind === kind).length,
                      0,
                    );
                    return (
                      <button
                        key={kind}
                        type="button"
                        className={`kind-chip ${off ? "off" : ""} ${count === 0 ? "empty" : ""}`}
                        title={`${kind} · ${count} 个（点击${off ? "显示" : "隐藏"}）`}
                        onClick={() =>
                          setHiddenKinds((prev) => {
                            const next = new Set(prev);
                            if (next.has(kind)) next.delete(kind);
                            else next.add(kind);
                            return next;
                          })
                        }
                      >
                        <span className={`kind-dot k-${kind}`} />
                        {label}
                      </button>
                    );
                  })}
                </span>
              </div>
              {blocks.length > 0 ? (
                <SpanTree
                  blocks={visibleBlocks}
                  selectedId={selected}
                  onSelect={setSelected}
                  query={needle}
                  collapsed={collapsed}
                  onToggleCollapse={(id) =>
                    setCollapsed((prev) => {
                      const next = new Set(prev);
                      if (next.has(id)) next.delete(id);
                      else next.add(id);
                      return next;
                    })
                  }
                />
              ) : (
                <p className="panel-hint">这个会话还没有 trace。</p>
              )}
            </section>

            {/* ── 右：详情 ── */}
            <section className="trace-right">
              {/* 头部：现在在看哪个 span（对齐 Langfuse） */}
              <div className="span-head">
                <span className={`span-head-icon k-${currentSpan?.kind ?? "custom"}`}>
                  {KIND_GLYPH[currentSpan?.kind ?? "custom"]}
                </span>
                <div className="span-head-main">
                  <div className="span-head-title">
                    {currentSpan?.name ?? "（未选中 span）"}
                    {currentSpan?.attrs?.agent ? (
                      <span className="span-head-agent" title="当前 span 所属 agent">
                        {String(currentSpan.attrs.agent)}
                      </span>
                    ) : null}
                    {currentSpan && (
                      <code className="span-head-id" title="span_id（落库主键）">
                        {currentSpan.id}
                      </code>
                    )}
                  </div>
                  <div className="span-head-meta">
                    {currentSpan ? metaOf(currentSpan) : null}
                  </div>
                </div>
                {/* 三个动作同一套风格 + 各自图标，**强制一行**（不换行）。
                    `+ Add to`（datasets）仍是预留。 */}
                <span className="span-head-actions">
                  <button
                    type="button"
                    className="btn btn-ghost"
                    disabled
                    title="即将支持（数据集）"
                  >
                    <Icon name="add" size={13} />
                    Add to
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    title="给这个 span 打分"
                    onClick={() => {
                      setTab("scores");
                      setFocus("score");
                    }}
                  >
                    <Icon name="edit" size={13} />
                    Annotate
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    title="给这个 span 留言"
                    onClick={() => {
                      setTab("scores");
                      setFocus("comment");
                    }}
                  >
                    <Icon name="message" size={13} />
                    Comment
                  </button>
                </span>
              </div>

              <div className="tabs">
                {(
                  [
                    ["preview", "Preview"],
                    ["attributes", "Attributes"],
                    ["scores", "Scores"],
                    ["log", "Log View"],
                  ] as [RightTab, string][]
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    className={tab === key ? "active" : ""}
                    onClick={() => setTab(key)}
                  >
                    {label}
                  </button>
                ))}
                <span className="spacer" />
                <div className="segmented small">
                  <button
                    type="button"
                    className={raw ? "" : "active"}
                    onClick={() => setRaw(false)}
                  >
                    Formatted
                  </button>
                  <button
                    type="button"
                    className={raw ? "active" : ""}
                    onClick={() => setRaw(true)}
                  >
                    JSON
                  </button>
                </div>
              </div>

              {tab === "preview" && <Preview span={currentSpan} raw={raw} />}

              {tab === "attributes" && (
                <Attributes span={currentSpan} spans={currentTrace?.spans ?? []} />
              )}

              {tab === "scores" && (
                <ScoresPanel
                  traceId={currentTrace?.id ?? ""}
                  spanId={selected}
                  focus={focus}
                  onChanged={() => void reload()}
                />
              )}

              {tab === "log" && (
                <LogView
                  spans={currentTrace?.spans ?? []}
                  start={currentTrace?.started_at ?? 0}
                />
              )}
            </section>
          </div>

        </>
      )}
    </Panel>
  );
}

/** 这些字段是 **Input/Output 本体**（几十 KB 文本），在 Preview 看 —— 这里不重复列。 */
const IO_KEYS = new Set(["input", "output", "args", "result", "query", "text"]);

/** 字段 → 中文标签 + 单位。没登记的字段落到「其他字段」。 */
const ATTR_LABELS: Record<string, string> = {
  call: "调用类型",
  provider: "provider",
  model: "模型",
  input_tokens: "输入 tokens",
  output_tokens: "输出 tokens",
  cache_read_tokens: "缓存读 tokens",
  cache_write_tokens: "缓存写 tokens",
  cost_usd: "成本",
  attempts: "尝试次数",
  ttft_ms: "TTFT（首 token）",
  ttfr_ms: "TTFR（首正文 token，答案开始）",
  agent: "agent",
  validator: "validator",
  on: "挂载点",
  action: "动作",
  reason: "原因",
  changed: "内容被改写",
  results: "命中条数",
  top_score: "最高分",
  stop_reason: "结束原因",
};

/** Attributes：**量化指标表**（不是原始 JSON 树 —— 那样会和 Preview 重复）。 */
function Attributes({
  span,
  spans,
}: {
  span: SpanOut | null;
  /** 整个 run 的 spans —— `run` 节点的指标是**从子 span 聚合**出来的 */
  spans: SpanOut[];
}) {
  if (!span) {
    return <p className="panel-hint">点中间任意一个 span 看它的指标。</p>;
  }
  const attrs = span.attrs ?? {};
  const elapsed = span.ended_at
    ? (span.ended_at - span.started_at) * 1000
    : null;
  const rows: { key: string; label: string; value: string }[] = [];
  const rest: Record<string, unknown> = {};

  // 耗时 / 状态在 span 自身字段上，不在 attrs 里
  if (elapsed !== null) {
    rows.push({ key: "__elapsed", label: "耗时", value: formatMs(elapsed) });
  }
  if (span.status !== "ok") {
    rows.push({ key: "__status", label: "状态", value: span.status });
  }

  // `run` 自己的 attrs 只有 input/system/output —— 量化指标要从子 span 聚合
  if (span.kind === "run" && spans.length > 0) {
    let tokens = 0;
    let cost = 0;
    let failed = 0;
    const kinds = new Map<string, number>();
    for (const item of spans) {
      if (item.kind === "run") continue;
      kinds.set(item.kind, (kinds.get(item.kind) ?? 0) + 1);
      const a = item.attrs ?? {};
      tokens += Number(a.input_tokens ?? 0) + Number(a.output_tokens ?? 0);
      if (typeof a.cost_usd === "number") cost += a.cost_usd;
      if (item.status === "error") failed += 1;
    }
    rows.push({ key: "__spans", label: "span 总数", value: String(spans.length) });
    rows.push({ key: "__tokens", label: "tokens（全 run）", value: formatTokens(tokens) });
    if (cost > 0) {
      rows.push({ key: "__cost", label: "成本（全 run）", value: `$${cost.toFixed(4)}` });
    }
    rows.push({
      key: "__failed",
      label: "失败 span",
      value: failed > 0 ? `${failed} 个` : "0",
    });
    rows.push({
      key: "__kinds",
      label: "构成",
      value: [...kinds.entries()]
        .sort((a, b) => b[1] - a[1])
        .map(([k, n]) => `${k}×${n}`)
        .join(" · "),
    });
  }

  for (const [key, value] of Object.entries(attrs)) {
    if (IO_KEYS.has(key)) continue;
    const label = ATTR_LABELS[key];
    if (label === undefined) {
      rest[key] = value;
      continue;
    }
    rows.push({ key, label, value: formatAttr(key, value) });
  }

  return (
    <div className="attrs-panel">
      {rows.length === 0 && <p className="panel-hint">这个 span 没有量化指标。</p>}
      {rows.length > 0 && (
        <table className="kv-table">
          <tbody>
            {rows.map((row) => (
              <tr key={row.key}>
                <th>{row.label}</th>
                <td>{row.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {Object.keys(rest).length > 0 && (
        <details className="attrs-rest">
          <summary>其他字段（{Object.keys(rest).length}）</summary>
          <div className="json-tree">
            <JsonTree value={rest} />
          </div>
        </details>
      )}
    </div>
  );
}

/** 按字段语义格式化：token 数用 k/M、毫秒用 s、成本带 `$`。 */
function formatAttr(key: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "number") {
    if (key === "cost_usd") return `$${value.toFixed(4)}`;
    if (key === "top_score") return value.toFixed(4);
    if (key.endsWith("_tokens")) return formatTokens(value);
    if (key.endsWith("_ms")) return formatMs(value);
    return String(value);
  }
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/** Preview：**选中 span 的输入 / 输出**（不是树的复述）。 */
function Preview({ span, raw }: { span: SpanOut | null; raw: boolean }) {
  if (!span) {
    return <p className="panel-hint">点中间任意一个 span 看它的输入输出。</p>;
  }
  // **没有「输入/输出」概念的内部步骤**（embedding / git.* / maintenance 父）：
  // 它们的 attrs 就是全部信息，直接列成参数表，别只显示「没有输入输出」。
  const OPAQUE_KINDS = new Set(["custom", "maintenance"]);
  // `embedding` 的 kind 是 `maintenance`（颜色归维护阶段），但**它有真正的
  // 输入输出**：要嵌的文本 → 向量维度。别让它掉进「参数表」那个兜底分支。
  const isEmbedding = span.name.startsWith("embedding");
  if (OPAQUE_KINDS.has(span.kind) && !isEmbedding) {
    const attrs = span.attrs ?? {};
    return (
      <>
        <p className="panel-hint">
          内部步骤（{span.kind}），没有可读的输入/输出。这里是它执行时的参数：
        </p>
        {Object.keys(attrs).length > 0 ? (
          <IoBlock label="参数" value={attrs} raw={raw} variant="kv" />
        ) : (
          <p className="panel-hint">（这个 span 没记参数）</p>
        )}
      </>
    );
  }

  const { input, output } = ioOf(span);
  return (
    <>
      {span.kind === "run" && span.attrs?.system ? (
        <IoBlock label="System" value={span.attrs.system} raw={raw} />
      ) : null}

      {span.kind === "turn" &&
      Array.isArray(span.attrs?.steering) &&
      span.attrs.steering.length > 0 ? (
        <IoBlock
          label="Steering"
          value={(span.attrs.steering as string[]).join("\n\n")}
          raw={raw}
          variant="pre"
        />
      ) : null}

      {span.kind === "guardrail" ? (
        // 护栏的「改了什么」要**并排**看，上下堆着看不出差异
        <div className="gr-diff">
          <div className="gr-side">
            <h5>原文</h5>
            <div className="gr-box before">{String(input ?? "—")}</div>
          </div>
          <div className="gr-arrow">→</div>
          <div className="gr-side">
            <h5>修正后</h5>
            <div className="gr-box after">{String(output ?? "—")}</div>
          </div>
        </div>
      ) : (
        <>
          <IoBlock
            label="Input"
            value={input}
            raw={raw}
            variant={span.kind === "tool" ? "kv" : "chat"}
          />
          <IoBlock
            label="Output"
            value={output}
            raw={raw}
            variant={
              span.kind === "tool"
                ? "pre"
                : span.kind === "retrieve"
                  ? "markdown"
                  : "chat"
            }
          />
        </>
      )}
    </>
  );
}

type IoVariant = "chat" | "pre" | "kv" | "markdown";

function IoBlock({
  label,
  value,
  raw,
  variant = "chat",
}: {
  label: string;
  value: unknown;
  raw: boolean;
  /** `chat` 按 `[role]` 渲染气泡；`kv` 对象用键值表；`pre` 一律等宽原文；
   *  `markdown` 用 ReactMarkdown（检索命中表格） */
  variant?: IoVariant;
}) {
  if (value === undefined || value === null || value === "") {
    return (
      <div className="io-sec">
        <h5>{label}</h5>
        <p className="panel-hint">这个 span 没有 {label.toLowerCase()}</p>
      </div>
    );
  }
  return (
    <div className="io-sec">
      <h5>
        {label}
        <button
          type="button"
          className="btn btn-ghost io-copy"
          onClick={() =>
            void navigator.clipboard.writeText(
              typeof value === "string" ? value : JSON.stringify(value, null, 2),
            )
          }
        >
          复制
        </button>
      </h5>
      {raw || variant === "pre" ? (
        <pre className="io-text">
          {typeof value === "string" ? value : JSON.stringify(value, null, 2)}
        </pre>
      ) : variant === "kv" && typeof value === "object" ? (
        // tool 的参数：**每个参数一行**，比折叠的 JSON 树好扫
        <table className="kv-table io-kv">
          <tbody>
            {Object.entries(value as Record<string, unknown>).map(([k, v]) => (
              <tr key={k}>
                <th>{k}</th>
                <td>
                  {typeof v === "string" ? v : <code>{JSON.stringify(v)}</code>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : variant === "markdown" && typeof value === "string" ? (
        <div className="markdown io-markdown">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{value}</ReactMarkdown>
        </div>
      ) : typeof value === "string" ? (
        <ChatPreview text={value} />
      ) : (
        <div className="json-tree">
          <JsonTree value={value} />
        </div>
      )}
    </div>
  );
}

const KIND_GLYPH: Record<string, string> = {
  run: "▣",
  turn: "↻",
  llm: "✦",
  tool: "⚙",
  retrieve: "⌕",
  guardrail: "⚠",
  custom: "·",
};

/** 右栏头部那行元信息：时间 / 时长 / ttft / 成本 / tokens / 模型。 */
function metaOf(span: SpanOut): React.ReactNode {
  const attrs = span.attrs ?? {};
  const items: string[] = [];
  if (span.started_at) {
    items.push(
      new Date(span.started_at * 1000).toLocaleString("zh-CN", { hour12: false }),
    );
  }
  if (span.ended_at) {
    items.push(formatMs((span.ended_at - span.started_at) * 1000));
  }
  for (const key of ["ttft_ms", "ttfr_ms"] as const) {
    const value = attrs[key];
    if (typeof value === "number") items.push(`${key.replace("_ms", "")}: ${formatMs(value)}`);
  }
  if (typeof attrs.cost_usd === "number") items.push(`$${attrs.cost_usd.toFixed(4)}`);
  const token = Number(attrs.input_tokens ?? 0) + Number(attrs.output_tokens ?? 0);
  if (token) items.push(`${formatTokens(token)} tokens`);
  if (attrs.model) items.push(String(attrs.model));
  if (attrs.call) items.push(`call: ${attrs.call}`);
  return items.map((item, index) => (
    <span key={index} className="meta-item">
      {item}
    </span>
  ));
}

/** 从 span 的 attrs 里取出「输入」「输出」这一对。 */
function ioOf(span: SpanOut): { input: unknown; output: unknown } {
  const attrs = span.attrs ?? {};
  // `embedding` 按 **name** 判断（它的 kind 是 `maintenance`）
  if (span.name.startsWith("embedding")) {
    const dims = attrs.dims;
    const chars = attrs.chars;
    return {
      input: attrs.preview,
      output: `${dims ? `${dims} 维` : "维度未知"}${chars ? ` · 原文 ${chars} 字` : ""}`,
    };
  }
  switch (span.kind) {
    case "run":
      // 最外层：`input` 是用户输入，`output` 是最终模型输出，
      // `system` 单独一块（由 `Preview` 额外渲染）
      return { input: attrs.input, output: attrs.output };
    case "tool":
      return { input: attrs.args, output: attrs.result };
    case "guardrail":
      return {
        input: attrs.input,
        output:
          attrs.text ||
          [attrs.action, attrs.reason].filter(Boolean).join(" · ") ||
          undefined,
      };
    case "llm":
      return { input: attrs.input, output: attrs.output };
    case "retrieve": {
      const hits = Number(attrs.results ?? 0);
      if (hits === 0) return { input: attrs.query, output: "没有命中" };
      // 命中明细 → markdown 表格（比「5 条」有用得多）
      const docs = (attrs.hit_docs as string[] | undefined) ?? [];
      const scores = (attrs.hit_scores as number[] | undefined) ?? [];
      const ids = (attrs.hit_ids as string[] | undefined) ?? [];
      if (docs.length === 0 && ids.length === 0) {
        const top = attrs.top_score;
        return {
          input: attrs.query,
          output: `命中 ${hits} 条${typeof top === "number" ? ` · 最高分 ${top.toFixed(4)}` : ""}`,
        };
      }
      // `Memory` 检索只回 ID 不回正文（`documents` 为空）→ 用 id 占内容列
      const count = Math.max(docs.length, ids.length);
      const rows = Array.from({ length: count }, (_, index) => {
        const score = scores[index];
        const id = ids[index] ?? "";
        const doc = docs[index];
        // 表格单元格里的 `|` 和换行要转义，否则整张表错位
        const cell = (doc ?? (id ? `\`${id}\`` : "—"))
          .replace(/\|/g, "\\|")
          .replace(/\n/g, " ");
        return `| ${index + 1} | ${cell} | ${
          typeof score === "number" ? score.toFixed(4) : "—"
        } |`;
      });
      const table = [
        "| # | 命中内容 | 分数 |",
        "| --- | --- | --- |",
        ...rows,
      ].join("\n");
      return { input: attrs.query, output: table };
    }
    default:
      return { input: attrs.input, output: attrs.output ?? attrs.stop_reason };
  }
}

/** Log View：等宽逐行，和 SDK 的 `render_tree()` 同形态，方便整段复制。 */
function LogView({ spans, start }: { spans: SpanOut[]; start: number }) {
  const text = spans
    .map((span) => {
      const parent = new Map(spans.map((item) => [item.id, item.parent_id]));
      let level = 0;
      let cursor = span.parent_id;
      while (cursor) {
        level += 1;
        cursor = parent.get(cursor) ?? null;
      }
      const took = span.ended_at
        ? formatMs((span.ended_at - span.started_at) * 1000)
        : "—";
      const offset = `+${Math.max(0, ((span.started_at || start) - start) * 1000).toFixed(0)}ms`;
      const flag = span.status === "warn" ? "  [warn]" : span.status === "error" ? "  [error]" : "";
      return `${"  ".repeat(level)}${span.kind.padEnd(9)} ${offset.padStart(9)}  ${took.padStart(7)}  ${span.name}${flag}`;
    })
    .join("\n");
  return (
    <>
      <div className="log-head">
        <span className="menu-hint">
          整个 run 的时间线（含全部 span）—— 不是选中 span 的子节点
        </span>
        <span className="spacer" />
        <button
          type="button"
          className="btn btn-ghost"
          onClick={() => void navigator.clipboard.writeText(text)}
        >
          复制
        </button>
      </div>
      <pre className="log-view">{text}</pre>
    </>
  );
}

function cacheOf(trace: TraceDetail | null): number {
  if (!trace) return 0;
  let total = 0;
  for (const span of trace.spans) {
    const value = span.attrs?.cache_read_tokens;
    if (typeof value === "number") total += value;
  }
  return total;
}
