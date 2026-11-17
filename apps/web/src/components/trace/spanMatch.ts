import type { SpanOut } from "../../api/types";

/**
 * span 是否命中查询 —— **名字 / kind / 内容**三处都查。
 *
 * 「内容」指 `attrs` 里的可读字段：工具参数与结果（`args` / `result`）、
 * 模型输入输出（`input` / `output`）、`system`/`task`、护栏的 `detail` 等。
 * 之前只查名字和 kind，想找「哪个 span 调用了 rm -rf」只能一个个点开看。
 */
const CONTENT_KEYS = [
  "args",
  "result",
  "input",
  "output",
  "system",
  "task",
  "detail",
  "label",
  "query",
  "error",
] as const;

export function spanMatches(span: SpanOut, needle: string): boolean {
  if (!needle) return true;
  if (span.name.toLowerCase().includes(needle)) return true;
  if (span.kind.toLowerCase().includes(needle)) return true;
  const attrs = (span.attrs ?? {}) as Record<string, unknown>;
  for (const key of CONTENT_KEYS) {
    const value = attrs[key];
    if (value === null || value === undefined) continue;
    const text = typeof value === "string" ? value : JSON.stringify(value);
    if (text && text.toLowerCase().includes(needle)) return true;
  }
  return false;
}
