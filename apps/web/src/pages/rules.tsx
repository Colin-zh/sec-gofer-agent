/** 安全护栏：审批规则 + 护栏，两个子标签。
 *
 * 版式对齐「智能体组件」页（`.tabs` + `.card-grid` / `.panel-table`）——
 * 两页都是「一堆可配置项」，用户不该学两套布局。
 */

import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import type { ApprovalRule, GuardrailOut, GuardrailSpec } from "../api/types";
import { GuardrailCard } from "../components/GuardrailCard";
import { Panel } from "../components/Panel";
import { IconButton } from "../components/IconButton";

type Tab = "rules" | "guardrails";

/** 把「仅那次参数」放行的那一组参数罗列出来（后端从 `args_key` 反解）。 */
function ArgList({ arguments: args }: { arguments: Record<string, unknown> | null }) {
  if (!args) return <span className="menu-hint">（参数已丢失）</span>;
  const entries = Object.entries(args);
  if (entries.length === 0) return <span className="menu-hint">（无参数）</span>;
  return (
    <dl className="rule-arg-list">
      {entries.map(([key, value]) => (
        <div key={key}>
          <dt>{key}</dt>
          <dd>
            {typeof value === "string" ? (
              value
            ) : (
              <code>{JSON.stringify(value, null, 2)}</code>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function RulesPage() {
  const [tab, setTab] = useState<Tab>("rules");
  const [rules, setRules] = useState<ApprovalRule[]>([]);
  const [guardrails, setGuardrails] = useState<GuardrailOut[]>([]);
  const [specs, setSpecs] = useState<GuardrailSpec[]>([]);
  const [picker, setPicker] = useState(false);
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const [r, g, sp] = await Promise.all([
        api.listRules(),
        api.listGuardrails(),
        api.listGuardrailSpecs(),
      ]);
      setRules(r);
      setGuardrails(g.items);
      setSpecs(sp.items);
      setError(null);
    } catch (exc) {
      setError(String(exc));
    }
  }, []);

  useEffect(() => {
    void reload();
    const onChange = () => void reload();
    window.addEventListener("sec:rules-changed", onChange);
    return () => window.removeEventListener("sec:rules-changed", onChange);
  }, [reload]);

  const enabled = guardrails.filter((item) => item.enabled).length;

  return (
    <Panel
      title="安全护栏"
      icon="security"
      subtitle="审批规则 + 护栏（guardrail）—— 改完立刻生效于下一个 run"
      actions={<IconButton icon="reload" title="重新加载" onClick={() => void reload()} />}
    >
      <div className="tabs">
        <button
          type="button"
          className={tab === "rules" ? "active" : ""}
          onClick={() => setTab("rules")}
        >
          审批规则 {rules.length}
        </button>
        <button
          type="button"
          className={tab === "guardrails" ? "active" : ""}
          onClick={() => setTab("guardrails")}
        >
          护栏 {enabled}/{guardrails.length}
        </button>
      </div>

      {error && <p className="panel-error">{error}</p>}

      {tab === "rules" && (
        <>
          <p className="panel-hint">
            「批准并记住」写下的规则。<strong>整个工具</strong> = 任意参数都放行；
            <strong>仅那次参数</strong> = 改一个字符就会重新询问。
          </p>
          {rules.length === 0 ? (
            <p className="panel-hint">还没有记住任何规则。</p>
          ) : (
            <table className="panel-table">
              <thead>
                <tr>
                  <th>工具</th>
                  <th>范围</th>
                  <th>放行的参数</th>
                  <th>创建时间</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rules.map((rule) => (
                  <tr key={rule.id}>
                    <td>
                      <code>{rule.tool_name}</code>
                    </td>
                    <td className={rule.scope === "tool" ? "scope-tool" : ""}>
                      {rule.scope === "tool" ? "整个工具" : "仅那次参数"}
                    </td>
                    <td className="rule-args">
                      {rule.scope === "tool" ? (
                        <span className="menu-hint">任意参数</span>
                      ) : (
                        <ArgList arguments={rule.arguments ?? null} />
                      )}
                    </td>
                    <td>{new Date(rule.created_at * 1000).toLocaleString()}</td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-danger"
                        onClick={async () => {
                          await api.forgetRule(rule.id);
                          await reload();
                        }}
                      >
                        撤销
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}

      {tab === "guardrails" && (
        <>
          <div className="guardrail-toolbar">
            <button
              type="button"
              className={picker ? "btn" : "btn btn-primary"}
              onClick={() => {
                // **收起时清搜索词**：不清的话下次打开还停在旧关键词上，
                // 列表只剩一两条，用户以为「加不了新的了」（实测反馈）。
                setPicker((v) => {
                  if (v) setQuery("");
                  return !v;
                });
              }}
            >
              {picker ? "取消" : "+ 新建护栏"}
            </button>
            <p className="panel-hint">
              开关和参数都是<strong>运行时行为</strong>：改完下一个 run 生效，不用重启。
              同一个护栏可以加多个实例，挂到不同阶段或配不同参数。
            </p>
          </div>

          {picker && (
            <div className="guardrail-picker">
              <input
                autoFocus
                type="search"
                placeholder="搜索护栏…（按名字或说明）"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
              <ul>
                {specs
                  .filter((spec) => {
                    const needle = query.trim().toLowerCase();
                    if (!needle) return true;
                    return (
                      spec.title.toLowerCase().includes(needle) ||
                      spec.summary.toLowerCase().includes(needle)
                    );
                  })
                  .map((spec) => (
                    <li key={spec.validator}>
                      <button
                        type="button"
                        onClick={async () => {
                          await api.createGuardrail(spec.validator);
                          setQuery("");
                          setPicker(false);
                          await reload();
                        }}
                      >
                        <span className="picker-title">
                          {spec.title}
                          {spec.is_llm && <span className="tag warn">LLM</span>}
                        </span>
                        <span className="picker-summary">{spec.summary}</span>
                        <span className="menu-hint">
                          {spec.on.join(" · ")} · {spec.param_count} 个参数
                        </span>
                      </button>
                    </li>
                  ))}
                {specs.length === 0 && <li className="menu-empty">（没有可选项）</li>}
              </ul>
            </div>
          )}

          {guardrails.length <= 1 && !picker && (
            <p className="panel-hint">
              还没有自定义护栏。点「+ 新建护栏」加一个 —— 比如挂 <code>input</code> 的禁词表。
            </p>
          )}

          <div className="card-grid">
            {guardrails.map((item) => (
              <GuardrailCard
                key={item.id}
                guardrail={item}
                onChanged={() => void reload()}
              />
            ))}
          </div>
        </>
      )}
    </Panel>
  );
}
