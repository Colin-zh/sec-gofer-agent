/** 可折叠的 JSON 树（对齐 Langfuse 的 Input/Output 预览）。
 *
 * 我们**不存 prompt / response 全文**（体积 + 可能含密钥），所以这里渲染的是
 * span 的 `attrs`。结构一样，都是递归 JSON。
 */

import { useState } from "react";

/** 超过这个长度先折起来（点一下看全文）—— **内容不丢**，只是别一次画一堆。 */
const FOLD_STRING = 2000;

export function JsonTree({
  value,
  name,
  depth = 0,
}: {
  value: unknown;
  name?: string;
  depth?: number;
}) {
  const [open, setOpen] = useState(depth < 2);

  if (Array.isArray(value)) {
    return (
      <Branch
        label={name}
        count={value.length}
        unit="Items"
        bracket={["[", "]"]}
        open={open}
        onToggle={() => setOpen((v) => !v)}
        depth={depth}
      >
        {value.map((item, index) => (
          <JsonTree key={index} value={item} name={String(index)} depth={depth + 1} />
        ))}
      </Branch>
    );
  }

  if (value !== null && typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>);
    return (
      <Branch
        label={name}
        count={entries.length}
        unit="Items"
        bracket={["{", "}"]}
        open={open}
        onToggle={() => setOpen((v) => !v)}
        depth={depth}
      >
        {entries.map(([key, item]) => (
          <JsonTree key={key} value={item} name={key} depth={depth + 1} />
        ))}
      </Branch>
    );
  }

  return (
    <div className="jt-leaf" style={{ paddingLeft: 8 + depth * 14 }}>
      {name !== undefined && <span className="jt-key">{name}:</span>}
      <Scalar value={value} />
    </div>
  );
}

function Branch({
  label,
  count,
  unit,
  bracket,
  open,
  onToggle,
  depth,
  children,
}: {
  label?: string;
  count: number;
  unit: string;
  bracket: [string, string];
  open: boolean;
  onToggle: () => void;
  depth: number;
  children: React.ReactNode;
}) {
  return (
    <div className="jt-branch">
      <button
        type="button"
        className="jt-head"
        style={{ paddingLeft: 8 + depth * 14 }}
        onClick={onToggle}
      >
        <span className={`caret-glyph ${open ? "open" : ""}`}>▸</span>
        {label !== undefined && <span className="jt-key">{label}:</span>}
        <span className="jt-bracket">{bracket[0]}</span>
        <span className="jt-count">
          {count} {unit}
        </span>
        {!open && <span className="jt-bracket">{bracket[1]}</span>}
      </button>
      {open && (
        <>
          {children}
          <div
            className="jt-close"
            style={{ paddingLeft: 8 + depth * 14 }}
          >
            {bracket[1]}
          </div>
        </>
      )}
    </div>
  );
}

function Scalar({ value }: { value: unknown }) {
  const [open, setOpen] = useState(false);
  if (value === null || value === undefined) {
    return <span className="jt-null">null</span>;
  }
  if (typeof value === "number") {
    return <span className="jt-num">{value}</span>;
  }
  if (typeof value === "boolean") {
    return <span className="jt-bool">{String(value)}</span>;
  }
  const text = String(value);
  const long = text.length > FOLD_STRING && !open;
  return (
    <span className="jt-str">
      "{long ? text.slice(0, FOLD_STRING) : text}"
      {long && (
        <button
          type="button"
          className="jt-expand"
          onClick={() => setOpen(true)}
        >
          … 展开剩余 {text.length - FOLD_STRING} 字
        </button>
      )}
      {!long && text.length > FOLD_STRING && (
        <button type="button" className="jt-expand" onClick={() => setOpen(false)}>
          收起
        </button>
      )}
    </span>
  );
}
