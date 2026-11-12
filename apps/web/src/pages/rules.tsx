/** 已记住的审批规则：查看 + 撤销。
 *
 * 这是「批准并记住」的安全阀 —— 用户能随时看到「哪些工具被永久放行」并撤销。
 */

import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import type { ApprovalRule } from "../api/types";
import { BackToChatButton } from "../components/BackToChatButton";
import { Icon } from "../components/Icon";

export function RulesPage() {
  const [rules, setRules] = useState<ApprovalRule[]>([]);

  const reload = useCallback(async () => {
    setRules(await api.listRules());
  }, []);

  useEffect(() => {
    void reload();
    const onChange = () => void reload();
    window.addEventListener("sec:rules-changed", onChange);
    return () => window.removeEventListener("sec:rules-changed", onChange);
  }, [reload]);

  return (
    <div className="rules-page">
      <header className="placeholder-head">
        <span className="placeholder-icon">
          <Icon name="pass" size={22} />
        </span>
        <div>
          <h1>已放行的工具</h1>
          <p>「批准并记住」写下的规则 —— 随时可以撤销</p>
        </div>
        <span className="spacer" />
        <BackToChatButton />
      </header>
      <p className="hint">
        这些是「批准并记住」写下的规则。<strong>整个工具</strong>=
        任意参数都放行；
        <strong>仅那次参数</strong>= 改一个字符就会重新询问。
      </p>
      {rules.length === 0 ? (
        <p className="empty">还没有记住任何规则。</p>
      ) : (
        <table>
          <thead>
            <tr>
              <th>工具</th>
              <th>范围</th>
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
                  {rule.scope === "tool"
                    ? "整个工具（任意参数）"
                    : "仅那次参数"}
                </td>
                <td>{new Date(rule.created_at * 1000).toLocaleString()}</td>
                <td>
                  <button
                    type="button"
                    className="btn btn-danger"
                    onClick={async () => {
                      await api.forgetRule(rule.id);
                      void reload();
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
    </div>
  );
}
