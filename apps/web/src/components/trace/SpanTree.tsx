/** span 树：**多 run 合并**展示，每个 run 内部带连接线 / 色条 / 对齐的时间线。
 *
 * 关键设计：
 *   ① **每个 run 单独归一化时间轴** —— run 之间可能间隔很久，共用一条轴会把
 *      短 run 压成一条线。所以 run 的条总是满宽，子 span 按它自己的 run 算偏移。
 *   ② **id 加 run 前缀** —— 不同 run 的 span path 都是 `run` / `run/turn-1`，
 *      直接合并会撞 key。
 *   ③ run 行的第二行显示**状态 + 指标**（`正常 · in 4.6M · out 13.9k`），
 *      和 tool 的 `args · result` 同一个位置。
 */

import { useMemo } from "react";

import { formatMs, type FlatSpan } from "./SpanWaterfall";

const KIND_ICON: Record<string, string> = {
  run: "▣",
  turn: "↻",
  llm: "✦",
  tool: "⚙",
  retrieve: "⌕",
  guardrail: "⚠",
  custom: "·",
};

const STATUS_TEXT: Record<string, string> = {
  ok: "正常",
  warn: "已修正",
  error: "出错",
};

/** 一个 run 在树里的一块。 */
export interface RunBlock {
  runId: string;
  status: string;
  /** `正常 · in 4.6M · out 13.9k · cache 3.9M` */
  metrics: string;
  flat: FlatSpan[];
  /** run 自己在全局轴上的起点（百分比 0-100）。 */
  runStartPct: number;
  /** run 自己在全局轴上占多宽（百分比）。run 之间**首尾相接**，不留空档。 */
  runWidthPct: number;
  /** 这个 run 的总时长（毫秒）—— **run 内部的 span 用它当分母**，
   *  也就是每个 run 内部各自铺满 100%，不和 run 的全局段对齐。 */
  runTotalMs: number;
}

export function SpanTree({
  blocks,
  selectedId,
  onSelect,
  query,
  collapsed,
  onToggleCollapse,
}: {
  blocks: RunBlock[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  query?: string;
  /** 折叠状态由父组件持有（左栏头部的「展开/收起」要改它） */
  collapsed: Set<string>;
  onToggleCollapse: (id: string) => void;
}) {
  const all = useMemo(() => blocks.flatMap((block) => block.flat), [blocks]);

  const childCount = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of all) {
      const parent = item.span.parent_id;
      if (parent) counts.set(parent, (counts.get(parent) ?? 0) + 1);
    }
    return counts;
  }, [all]);

  const needle = (query ?? "").trim().toLowerCase();

  if (blocks.length === 0) return <p className="panel-hint">没有匹配的 span。</p>;

  return (
    <div className="span-tree">
      {blocks.map((block) => {
        // 折叠：遇到折叠节点，跳过它后面所有更深的节点
        const rows: FlatSpan[] = [];
        let hiddenBelow: number | null = null;
        for (const item of block.flat) {
          if (hiddenBelow !== null && item.depth > hiddenBelow) continue;
          hiddenBelow = null;
          rows.push(item);
          if (collapsed.has(item.span.id)) hiddenBelow = item.depth;
        }
        if (rows.length === 0) return null;

        // **run 行**：在全局轴上占自己那段（run 之间首尾相接）。
        // **run 内部的 span**：用该 run 的 100% 轴（各自归一化）——
        // 两者刻意不对齐：run 的条回答「这几轮 run 谁先谁后」，
        // span 的条回答「这一轮里谁慢」。
        const scale = block.runTotalMs > 0 ? block.runTotalMs : 1;
        const siblingsMs = new Map<string | null, number>();
        for (const item of block.flat) {
          const key = item.span.parent_id;
          siblingsMs.set(key, (siblingsMs.get(key) ?? 0) + item.durationMs);
        }

        return (
          <div className="run-block" key={block.runId}>
            {rows.map((item) => {
              const { span: node, durationMs, ancestorsLast, isLast } = item;
              const heat = heatOf(durationMs, siblingsMs.get(node.parent_id) ?? durationMs);
              const kids = childCount.get(node.id) ?? 0;
              const open = !collapsed.has(node.id);
              // **只有主 run 的根（`parent_id === null`）才按 run 渲染**：
              // 子 run（`as_tool`）的根 `parent_id` 指向 `agent:*`，若也走 run
              // 分支（全局轴），它的条会铺满 100%，而它实际只占主 run 的一小段
              // （实测：subagent 的 run span 全 100%）。
              const isRun = node.kind === "run" && node.parent_id === null;
              const hit =
                needle.length > 0 &&
                (node.name.toLowerCase().includes(needle) ||
                  node.kind.toLowerCase().includes(needle));
              // run 行的第二行：状态 + 指标（类似 tool 的 `args · result`）
              const subline = isRun ? block.metrics : attrHint(node.attrs);
              return (
                <button
                  key={node.id}
                  type="button"
                  className={[
                    "tn",
                    isRun ? "is-run" : "",
                    selectedId === node.id ? "selected" : "",
                    node.status === "error" ? "err" : "",
                    node.status === "warn" ? "warn" : "",
                    hit ? "hit" : "",
                  ]
                    .filter(Boolean)
                    .join(" ")}
                  onClick={() => onSelect(node.id)}
                >
                  {/* 连接线 */}
                  <span className="tn-rails">
                    {ancestorsLast.map((last, index) => (
                      <span key={index} className={`rail ${last ? "blank" : "pipe"}`} />
                    ))}
                    <span className={`rail ${isLast ? "last" : "tee"}`} />
                  </span>

                  {/* 折叠开关 */}
                  <span
                    className={`tn-fold ${kids > 0 ? "" : "empty"}`}
                    role="presentation"
                    onClick={(event) => {
                      if (kids === 0) return;
                      event.stopPropagation();
                      onToggleCollapse(node.id);
                    }}
                  >
                    {kids > 0 ? (open ? "▾" : "▸") : ""}
                  </span>

                  {/* kind 色条 */}
                  <span className={`tn-kindbar k-${node.kind}`} />

                  <span className="tn-body">
                    <span className="tn-line">
                      <span className="tn-icon">{KIND_ICON[node.kind] ?? "·"}</span>
                      <span className="tn-name">{node.name}</span>
                      <code className="tn-kind">{node.kind}</code>
                      {node.status === "warn" && (
                        <em className="tn-badge warn">已修正</em>
                      )}
                      {node.status === "error" && (
                        <em className="tn-badge err">出错</em>
                      )}
                      {kids > 0 && !open && <em className="tn-more">+{kids}</em>}
                      <span className={`tn-dur ${heat}`}>{formatMs(durationMs)}</span>
                    </span>
                    <span className="tn-subline">
                      <span
                        className="tn-sub"
                        style={{ paddingLeft: `${(item.depth + 1) * 18 + 33}px` }}
                      >
                        {isRun && (
                          <em className={`run-state ${block.status}`}>
                            {STATUS_TEXT[block.status] ?? block.status}
                          </em>
                        )}
                        {node.attrs?.agent ? (
                          <em className="tn-agent" title="所属 agent">{String(node.attrs.agent)}</em>
                        ) : null}
                        {subline}
                      </span>
                      <span className="tn-gauge">
                        <span
                          className={`tn-gauge-bar k-${node.kind}`}
                          style={
                            isRun
                              ? {
                                  left: `${block.runStartPct}%`,
                                  width: `${Math.max(0.6, block.runWidthPct)}%`,
                                }
                              : {
                                  left: `${Math.min(
                                    100,
                                    (item.offsetMs / scale) * 100,
                                  )}%`,
                                  width: `${Math.max(
                                    0.6,
                                    Math.min(100, (durationMs / scale) * 100),
                                  )}%`,
                                }
                          }
                        />
                      </span>
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
        );
      })}
    </div>
  );
}

/** 占同级总时长的比重 → 热力档位（>55% 慢 / >25% 中 / 其余快）。 */
function heatOf(durationMs: number, siblingsMs: number): string {
  const ratio = siblingsMs > 0 ? durationMs / siblingsMs : 0;
  if (ratio > 0.55) return "hot";
  if (ratio > 0.25) return "warm";
  return "cool";
}

/** 名字下面那行小字：挑最有信息量的几个 attrs。 */
function attrHint(attrs: Record<string, unknown> | undefined): string {
  if (!attrs) return "";
  const parts: string[] = [];
  if (attrs.call) parts.push(String(attrs.call));
  if (attrs.input_tokens) parts.push(`in ${attrs.input_tokens}`);
  if (attrs.output_tokens) parts.push(`out ${attrs.output_tokens}`);
  if (attrs.args) parts.push("args");
  if (attrs.result) parts.push("result");
  if (attrs.validator) parts.push(String(attrs.validator));
  if (attrs.action) parts.push(String(attrs.action));
  if (attrs.stop_reason) parts.push(String(attrs.stop_reason));
  return parts.join(" · ");
}
