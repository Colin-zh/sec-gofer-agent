/** 记住「用户最后在看的会话」。
 *
 * 占位页（`/tools` `/memory` …）右上角的「返回对话」用它跳回去。
 *
 * **为什么不用 `navigate(-1)`**：
 * ① 用户可能直接打开 `/tools`（没有历史可退）→ 退到应用外，白屏
 * ② 用户在两个占位页之间来回点之后，-1 只是在占位页之间打转
 *
 * 「返回之前的对话」问的是**哪个会话**，不是**哪一页**。
 */

const KEY = "sec:last-session";

export function rememberSession(sessionId: string): void {
  // 草稿态（`new`）没有 id，别记
  if (!sessionId || sessionId === "new") return;
  try {
    window.localStorage.setItem(KEY, sessionId);
  } catch {
    // 隐私模式下 localStorage 会抛，忽略即可
  }
}

export function lastSession(): string | null {
  try {
    return window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
}
