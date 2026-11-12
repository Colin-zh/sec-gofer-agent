/** 内联审批卡片（不是模态 —— 弹窗会遮住用户正在看的上下文）。
 *
 * 设计见 `docs/notes/SecGoferWeb/chat.md`：
 * 「批准并记住」是 web 比 desktop 强的地方（写进 ExecutionRules），P0 先留按钮。
 */

import { useState } from "react";

import type { PendingApproval } from "../api/types";
import { Icon } from "./Icon";

interface Props {
  pending: PendingApproval;
  onApprove: (
    args: Record<string, unknown> | null,
    remember: "tool" | "exact" | null,
  ) => void;
  onDeny: () => void;
  busy?: boolean;
}

export function ApprovalCard({ pending, onApprove, onDeny, busy }: Props) {
  const [args, setArgs] = useState<Record<string, unknown>>(
    pending.suggestion ?? pending.arguments,
  );
  const [edited, setEdited] = useState(false);
  const suggestion = pending.suggestion;

  return (
    <div className="approval-card">
      <div className="approval-head">
        <span className="badge badge-warn">
          <Icon name="pin" size={12} />
          需要审批
        </span>
        <code className="tool-name">{pending.name}</code>
      </div>

      <pre className="approval-args">{JSON.stringify(args, null, 2)}</pre>

      {suggestion != null && (
        <div className="approval-suggestion">
          <span>模型建议的更安全参数：</span>
          <pre>{JSON.stringify(suggestion, null, 2)}</pre>
          <button
            type="button"
            onClick={() => {
              setArgs(suggestion);
              setEdited(false);
            }}
          >
            采纳建议
          </button>
        </div>
      )}

      <div className="approval-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() => onApprove(edited ? args : null, null)}
        >
          批准
        </button>
        {suggestion != null && (
          <button
            type="button"
            disabled={busy}
            onClick={() => onApprove(suggestion, null)}
          >
            按建议执行
          </button>
        )}
        <button
          type="button"
          className="btn btn-danger"
          disabled={busy}
          onClick={onDeny}
        >
          拒绝
        </button>
        <button
          type="button"
          className="btn"
          disabled={busy}
          title={`以后 ${pending.name} 不再逐次审批（整个工具放行，含任意参数）`}
          onClick={() => {
            if (
              window.confirm(
                `记住后，${pending.name} 的所有调用都会自动放行（不再询问）。确认？`,
              )
            ) {
              onApprove(edited ? args : null, "tool");
            }
          }}
        >
          批准并记住
        </button>
        <button
          type="button"
          className="btn"
          disabled={busy}
          title="只记住完全相同的参数，下次改一个字符就会再问"
          onClick={() => onApprove(edited ? args : null, "exact")}
        >
          只记住这次
        </button>
      </div>

      <details>
        <summary>手动改参数</summary>
        <textarea
          rows={6}
          value={JSON.stringify(args, null, 2)}
          onChange={(event) => {
            try {
              setArgs(
                JSON.parse(event.target.value) as Record<string, unknown>,
              );
              setEdited(true);
            } catch {
              /* 用户还在输，忽略 */
            }
          }}
        />
      </details>
    </div>
  );
}
