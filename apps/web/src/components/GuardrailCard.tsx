/** 一条护栏的卡片：和「智能体组件」里的智能体卡片同一套视觉。
 *
 * 折叠态只有「标题 + 标签 + 描述 + 挂载点 + 开关」，参数要在点「配置 N 项」后
 * 才展开 —— 33 个 validator 全把参数摊开会把页面撑成一片表单，没人看得下去。
 *
 * 参数控件**由 `type` 字符串驱动**（见 SDK 的 `guardrails/registry.py`）：
 *
 * | type | 控件 |
 * | --- | --- |
 * | `string` / `string?` | 文本框（值按 JSON 解析，数字/布尔也能填） |
 * | `list[string]` | 多行文本，一行一个 |
 * | `int` / `float` | number 输入 |
 * | `bool` | 勾选 |
 * | `choice:a|b|c` | 下拉 |
 *
 * 所以**加一个 validator 不用改这里**。
 */

import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import { Icon } from "./Icon";
import type { GuardrailOut, GuardrailParam } from "../api/types";

interface Props {
  guardrail: GuardrailOut;
  onChanged: () => void;
}

export function GuardrailCard({ guardrail, onChanged }: Props) {
  const [values, setValues] = useState<Record<string, unknown>>(guardrail.values);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // 服务端配置变了（切用户 / 别人改过）→ 重置本地草稿
  useEffect(() => {
    setValues(guardrail.values);
  }, [guardrail.values]);

  const save = useCallback(
    async (body: {
      enabled?: boolean;
      values?: Record<string, unknown>;
      on?: string[];
      on_fail?: string;
    }) => {
      setBusy(true);
      try {
        await api.patchGuardrail(guardrail.id, body);
        setError(null);
        onChanged();
      } catch (exc) {
        setError(String(exc));
      } finally {
        setBusy(false);
      }
    },
    [guardrail.id, onChanged],
  );

  const dirty = JSON.stringify(values) !== JSON.stringify(guardrail.values);

  return (
    <article className={`card guardrail-card ${guardrail.enabled ? "on" : ""}`}>
      <header className="guardrail-head">
        <h3>{guardrail.title}</h3>
        {(() => {
          // id 形如 `local@BanList@2` —— 最后一段是序号，`@1` 和内置 `@0` 不标
          const seq = guardrail.id.split("@").at(-1) ?? "";
          return seq !== "1" && seq !== "0" ? <span className="tag">#{seq}</span> : null;
        })()}
        {guardrail.is_llm && (
          <span className="tag warn" title="每次执行会调用一次模型">
            LLM
          </span>
        )}
        {guardrail.locked && (
          <span className="tag" title="审批链的核心，不可关闭">
            内置 · 锁定
          </span>
        )}
        <span className="spacer" />
        <button
          type="button"
          className={`switch ${guardrail.enabled ? "on" : ""}`}
          role="switch"
          aria-checked={guardrail.enabled}
          aria-label={`${guardrail.enabled ? "关闭" : "开启"} ${guardrail.title}`}
          disabled={guardrail.locked || busy}
          title={
            guardrail.locked
              ? "审批链的核心，不可关闭"
              : guardrail.enabled
                ? "点击关闭"
                : "点击开启"
          }
          onClick={() =>
            void save({ enabled: !guardrail.enabled, values })
          }
        />
      </header>

      <p className="card-desc">{guardrail.summary}</p>

      <dl className="card-meta">
        <div>
          <dt>挂载</dt>
          <dd>{guardrail.on.join(" · ") || "（未选）"}</dd>
        </div>
        <div>
          <dt>失败动作</dt>
          <dd title={guardrail.action_docs?.[guardrail.on_fail] ?? ""}>
            {guardrail.on_fail}
          </dd>
        </div>
        <div>
          <dt>参数</dt>
          <dd>{guardrail.params.length}</dd>
        </div>
        <div>
          <dt>已触发</dt>
          <dd className={guardrail.triggers > 0 ? "guardrail-triggers" : ""}>
            {guardrail.triggers}
          </dd>
        </div>
      </dl>

      <div className="guardrail-links">
        {guardrail.params.length > 0 && (
          <button type="button" className="btn-link" onClick={() => setOpen((v) => !v)}>
            {open ? "收起配置" : `配置 ${guardrail.params.length} 项`}
          </button>
        )}
        <span className="spacer" />
        {/* **只要不是内置锁定项（`ToolCallApproval@0`）都能删** —— 之前
            额外排除了 `@1`，导致用户建的第一个实例删不掉（实测反馈）。 */}
        {!guardrail.locked && (
          <button
            type="button"
            className="btn-icon danger"
            title="删除这个实例"
            aria-label="删除这个实例"
            onClick={async () => {
              await api.deleteGuardrail(guardrail.id);
              onChanged();
            }}
          >
            <Icon name="delete" size={14} />
          </button>
        )}
      </div>

      {open && (
        <div className="param-grid">
          <div className="param-row" style={{ gridColumn: "1 / -1" }}>
            <label className="param-label">
              <code>挂载点</code>
              <span className="menu-hint">同一个 validator 挂到不同阶段就是两个实例</span>
            </label>
            <div className="on-choices">
              {(guardrail.available_on ?? guardrail.on).map((eventName) => (
                <label
                  key={eventName}
                  className="checkbox on-choice"
                  title={guardrail.event_docs?.[eventName] ?? ""}
                >
                  <input
                    type="checkbox"
                    checked={guardrail.on.includes(eventName)}
                    onChange={(event) => {
                      const next = event.target.checked
                        ? [...guardrail.on, eventName]
                        : guardrail.on.filter((name) => name !== eventName);
                      void save({ enabled: guardrail.enabled, values, on: next });
                    }}
                  />
                  <span>
                    <code>{eventName}</code>
                    <em>{guardrail.event_docs?.[eventName] ?? ""}</em>
                  </span>
                </label>
              ))}
            </div>
          </div>
        </div>
      )}

      {open && guardrail.params.length > 0 && (
        <div className="param-grid">
          {guardrail.params.map((param) => (
            <ParamField
              key={param.name}
              param={param}
              value={values[param.name]}
              onChange={(next) =>
                setValues((prev) => {
                  const copy = { ...prev };
                  if (next === undefined) delete copy[param.name];
                  else copy[param.name] = next;
                  return copy;
                })
              }
            />
          ))}

          <div className="param-row" style={{ gridColumn: "1 / -1" }}>
            <label className="param-label">
              <code>失败动作</code>
              <span className="menu-hint">
                {guardrail.action_docs?.[guardrail.on_fail] ?? "validator 的默认处理方式"}
              </span>
            </label>
          </div>

          {guardrail.prompt_preview && (
            <div className="param-row" style={{ gridColumn: "1 / -1" }}>
              <label className="param-label">
                <code>提示词预览</code>
                <span className="menu-hint">
                  LLM 式判定 —— 目前只读，不允许自定义（能改就等于能绕过）
                </span>
              </label>
              <pre className="prompt-preview">{guardrail.prompt_preview}</pre>
            </div>
          )}
        </div>
      )}

      {error && <p className="panel-error">{error}</p>}

      {dirty && (
        <div className="guardrail-actions">
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() =>
              void save({
                enabled: guardrail.enabled,
                // 保存时才清洗：列表类参数去掉空行和首尾空格；全空则传
                // `undefined`（表示「用 validator 的默认值」，比如内置禁词表）
                values: Object.fromEntries(
                  Object.entries(values).map(([key, value]) => {
                    if (!Array.isArray(value)) return [key, value];
                    const cleaned = value
                      .map((item) => String(item).trim())
                      .filter(Boolean);
                    return [key, cleaned.length > 0 ? cleaned : undefined];
                  }),
                ),
              })
            }
          >
            保存参数
          </button>
          <button type="button" className="btn" onClick={() => setValues(guardrail.values)}>
            撤销
          </button>
        </div>
      )}
    </article>
  );
}

// ── 参数控件 ────────────────────────────────────────────

function ParamField({
  param,
  value,
  onChange,
}: {
  param: GuardrailParam;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const raw = param.type;
  const nullable = raw.endsWith("?");
  const kind = nullable ? raw.slice(0, -1) : raw;
  const hint = nullable ? "可空" : param.required ? "必填" : "";
  const label = (
    <label className="param-label" htmlFor={`p-${param.name}`}>
      <code>{param.name}</code>
      {param.required && <span className="param-required">*</span>}
      {param.description && (
        <span className="menu-hint" title={param.description}>
          {param.description.slice(0, 40)}
        </span>
      )}
    </label>
  );

  if (kind === "bool") {
    return (
      <div className="param-row">
        {label}
        <input
          id={`p-${param.name}`}
          type="checkbox"
          checked={Boolean(value)}
          onChange={(event) => onChange(event.target.checked)}
        />
      </div>
    );
  }

  if (kind === "int" || kind === "float") {
    return (
      <div className="param-row">
        {label}
        <input
          id={`p-${param.name}`}
          type="number"
          step={kind === "float" ? "any" : "1"}
          value={value === undefined || value === null ? "" : String(value)}
          placeholder={param.example || hint}
          onChange={(event) => {
            const text = event.target.value.trim();
            if (text === "") return onChange(undefined);
            const num = Number(text);
            onChange(Number.isNaN(num) ? undefined : num);
          }}
        />
      </div>
    );
  }

  if (kind.startsWith("choice:")) {
    const options = kind.slice("choice:".length).split("|");
    return (
      <div className="param-row">
        {label}
        <select
          id={`p-${param.name}`}
          value={value === undefined || value === null ? "" : String(value)}
          onChange={(event) => onChange(event.target.value || undefined)}
        >
          <option value="">
            {param.example ? `如：${param.example}` : hint || "（未选）"}
          </option>
          {options.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      </div>
    );
  }

  if (kind.startsWith("list[")) {
    const text = Array.isArray(value) ? (value as unknown[]).join("\n") : "";
    return (
      <div className="param-row">
        {label}
        <textarea
          id={`p-${param.name}`}
          rows={3}
          placeholder={param.example || `一行一个${hint ? `（${hint}）` : ""}`}
          value={text}
          onChange={(event) => {
            // **不能在这里过滤空行**：用户敲 Enter 得到一个空行，过滤掉之后
            // textarea 立刻变回上一行的内容 —— 看起来就是「不能换行输入多个」
            // （实测反馈）。空行留到保存时再清洗。
            onChange(event.target.value.split("\n"));
          }}
        />
      </div>
    );
  }

  // `string`：数字 / 布尔按字面量解析，其余当字符串
  const text = value === undefined || value === null ? "" : String(value);
  return (
    <div className="param-row">
      {label}
      <input
        id={`p-${param.name}`}
        type="text"
        value={text}
        placeholder={param.example || hint}
        onChange={(event) => {
          const next = event.target.value;
          if (next === "") return onChange(undefined);
          if (next === "true") return onChange(true);
          if (next === "false") return onChange(false);
          const num = Number(next);
          onChange(Number.isNaN(num) ? next : num);
        }}
      />
    </div>
  );
}
