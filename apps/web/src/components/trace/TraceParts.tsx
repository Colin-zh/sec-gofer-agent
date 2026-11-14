/** span 详情面板 + 统计卡 + 筛选条。
 *
 * 全部只读展示：值都来自后端的 `TraceOut` / `SpanOut`，前端不算任何语义
 * （层级、耗时、状态都由 SDK 的 `Span` 决定并落库）。
 */

import type { SpanOut, TraceOut, TraceStats } from "../../api/types";
import { formatMs } from "./SpanWaterfall";

// ── 统计卡 ──────────────────────────────────────────────

export function TraceStatsBar({ stats }: { stats: TraceStats | null }) {
  const cards: { label: string; value: string; tone?: string }[] = stats
    ? [
        { label: "runs", value: String(stats.runs) },
        { label: "p50", value: stats.p50_ms ? formatMs(stats.p50_ms) : "—" },
        { label: "p95", value: stats.p95_ms ? formatMs(stats.p95_ms) : "—" },
        {
          label: "错误率",
          value: `${(stats.error_rate * 100).toFixed(1)}%`,
          tone: stats.error_rate > 0.05 ? "bad" : undefined,
        },
        {
          label: "tokens",
          value: formatTokens(stats.input_tokens + stats.output_tokens),
        },
        {
          label: "成本",
          value: stats.cost_usd > 0 ? `$${stats.cost_usd.toFixed(4)}` : "—",
        },
      ]
    : [];
  return (
    <div className="stats-row">
      {cards.map((card) => (
        <div key={card.label} className={`stat-card ${card.tone ?? ""}`}>
          <span className="stat-label">{card.label}</span>
          <strong className="stat-value">{card.value}</strong>
        </div>
      ))}
    </div>
  );
}

export function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

// ── 列表行 ──────────────────────────────────────────────

export function TraceRowView({
  item,
  active,
  onClick,
}: {
  item: TraceOut;
  active: boolean;
  onClick: () => void;
}) {
  const when = new Date(item.started_at * 1000);
  return (
    <button
      type="button"
      className={`trace-row ${active ? "selected" : ""}`}
      onClick={onClick}
    >
      <span className="tr-time">
        {when.toLocaleTimeString("zh-CN", { hour12: false })}
      </span>
      <span className="tr-session">{item.session_id.slice(0, 10)}</span>
      <span className={`tr-status ${item.status}`}>
        {item.status === "error" ? "出错" : "正常"}
      </span>
      <span className="tr-num">
        {item.duration_ms ? formatMs(item.duration_ms) : "—"}
      </span>
      <span className="tr-num">
        {formatTokens(item.input_tokens + item.output_tokens)}
      </span>
      <span className="tr-num">
        {item.cost_usd ? `$${item.cost_usd.toFixed(4)}` : "—"}
      </span>
      <span className="tr-user">{item.user_id}</span>
    </button>
  );
}

// ── span 详情 ───────────────────────────────────────────

export function SpanAttrs({ span }: { span: SpanOut | null }) {
  if (!span) {
    return <p className="panel-hint">点上面任意一条 span 看详情。</p>;
  }
  const entries = Object.entries(span.attrs ?? {});
  return (
    <div className="span-detail">
      <h4>{span.name}</h4>
      <dl className="kv">
        <dt>kind</dt>
        <dd>
          <code>{span.kind}</code>
        </dd>
        <dt>耗时</dt>
        <dd>
          {span.ended_at
            ? formatMs((span.ended_at - span.started_at) * 1000)
            : "进行中"}
        </dd>
        {span.error && (
          <>
            <dt>错误</dt>
            <dd className="kv-error">{span.error}</dd>
          </>
        )}
      </dl>
      {entries.length > 0 && (
        <table className="kv-table">
          <tbody>
            {entries.map(([key, value]) => (
              <tr key={key}>
                <th>{key}</th>
                <td>
                  <code>{formatValue(value)}</code>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}
