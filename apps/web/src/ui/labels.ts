/** 状态文案：一处定义（侧栏和聊天页头部共用）。 */

import type { SessionStatus } from "../api/types";

export const STATUS_LABEL: Record<string, string> = {
  idle: "未开始",
  running: "运行中",
  waiting_input: "等审批",
  done: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

export function statusLabel(status: SessionStatus | string): string {
  return STATUS_LABEL[status] ?? String(status);
}
