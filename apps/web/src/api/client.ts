/** fetch 包装：统一 baseURL、身份头、错误规整。 */

import type {
  AgentDetail,
  AgentSummary,
  ApprovalRule,
  CommandOut,
  CorpusOut,
  FeedbackOut,
  McpServer,
  MemoryEntry,
  Rating,
  RunStarted,
  SearchHitOut,
  SessionDetail,
  SessionSummary,
  ToolOut,
  TraceDetail,
  TraceOut,
} from "./types";

const BASE = "/api";

/** 身份：反代注入的 `X-Sec-User`；本地开发用 localStorage 便于切人。 */
export function currentUser(): string {
  return localStorage.getItem("sec.user") ?? "local";
}

export function setCurrentUser(userId: string): void {
  localStorage.setItem("sec.user", userId);
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-Sec-User": currentUser(),
      ...init.headers,
    },
  });
  if (!response.ok) {
    // FastAPI 的错误体是 {detail: string}（HTTPException）或 {detail: [...]}（校验）
    let message = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") message = body.detail;
      else if (body.detail) message = JSON.stringify(body.detail);
    } catch {
      /* 保留 statusText */
    }
    throw new ApiError(response.status, message);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  listSessions: () =>
    request<{ items: SessionSummary[] }>("/sessions").then(
      (body) => body.items,
    ),

  createSession: (name = "") =>
    request<{ id: string }>("/sessions", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),

  getSession: (sessionId: string) =>
    request<SessionDetail>(`/sessions/${sessionId}`),

  /** 改会话级配置（name / agent_id / memory_enabled / knowledge_corpora）。 */
  patchSession: (sessionId: string, body: Record<string, unknown>) =>
    request<void>(`/sessions/${sessionId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  renameSession: (sessionId: string, name: string) =>
    request<void>(`/sessions/${sessionId}`, {
      method: "PATCH",
      body: JSON.stringify({ name }),
    }),

  deleteSession: (sessionId: string, version: number) =>
    request<void>(`/sessions/${sessionId}?version=${version}`, {
      method: "DELETE",
    }),

  forkSession: (sessionId: string, fromEntryId: string | null, name: string) =>
    request<{ id: string }>(`/sessions/${sessionId}/fork`, {
      method: "POST",
      body: JSON.stringify({ from_entry_id: fromEntryId, name }),
    }),

  sendMessage: (
    sessionId: string,
    text: string,
    mode: "replace" | "steer" | "followup" = "replace",
  ) =>
    request<RunStarted>(`/sessions/${sessionId}/messages`, {
      method: "POST",
      body: JSON.stringify({ text, mode }),
    }),

  cancelRun: (sessionId: string) =>
    request<{ cancelled: boolean }>(`/sessions/${sessionId}/cancel`, {
      method: "POST",
    }),

  approve: (
    sessionId: string,
    toolUseId: string,
    args: Record<string, unknown> | null,
    remember: "tool" | "exact" | null = null,
  ) =>
    request<RunStarted>(
      `/sessions/${sessionId}/approvals/${toolUseId}/approve`,
      {
        method: "POST",
        body: JSON.stringify({ arguments: args, remember }),
      },
    ),

  listRules: () =>
    request<{ items: ApprovalRule[] }>("/approval-rules").then((b) => b.items),

  forgetRule: (ruleId: string) =>
    request<void>(`/approval-rules/${ruleId}`, { method: "DELETE" }),

  deny: (sessionId: string, toolUseId: string) =>
    request<RunStarted>(`/sessions/${sessionId}/approvals/${toolUseId}/deny`, {
      method: "POST",
    }),

  // ── 反馈 ──
  putFeedback: (
    sessionId: string,
    entryId: string,
    patch: { rating?: Rating | null; marked?: boolean } = {},
  ) =>
    request<FeedbackOut>(
      `/sessions/${sessionId}/messages/${entryId}/feedback`,
      {
        method: "PUT",
        body: JSON.stringify(patch),
      },
    ),

  /** 重新生成某条回复（不重复追加用户提问）。 */
  retryMessage: (sessionId: string, entryId: string) =>
    request<RunStarted>(`/sessions/${sessionId}/retry/${entryId}`, {
      method: "POST",
    }),

  deleteFeedback: (sessionId: string, entryId: string) =>
    request<void>(`/sessions/${sessionId}/messages/${entryId}/feedback`, {
      method: "DELETE",
    }),

  listFeedback: (sessionId: string) =>
    request<{ items: FeedbackOut[] }>(`/sessions/${sessionId}/feedback`).then(
      (b) => b.items,
    ),

  // ── agents / tools / commands / traces / memory / knowledge ──

  listAgents: () =>
    request<{ items: AgentSummary[]; error: string | null }>("/agents"),
  getAgent: (id: string) => request<AgentDetail>(`/agents/${id}`),
  putAgent: (id: string, patch: Record<string, unknown>) =>
    request<AgentDetail>(`/agents/${id}`, {
      method: "PUT",
      body: JSON.stringify(patch),
    }),

  listTools: () => request<{ items: ToolOut[]; incoming: ToolOut[] }>("/tools"),
  listMcp: () => request<{ items: McpServer[] }>("/mcp/servers"),
  connectMcp: (body: Record<string, unknown>) =>
    request<McpServer>("/mcp/servers", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  disconnectMcp: (name: string) =>
    request<void>(`/mcp/servers/${name}`, { method: "DELETE" }),

  listCommands: () => request<{ items: CommandOut[] }>("/commands"),

  listTraces: (sessionId?: string) =>
    request<{ items: TraceOut[] }>(
      `/traces${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""}`,
    ),
  getTrace: (id: string) => request<TraceDetail>(`/traces/${id}`),
  deleteTrace: (id: string) =>
    request<void>(`/traces/${id}`, { method: "DELETE" }),

  listMemories: (kind?: string) =>
    request<{ items: MemoryEntry[]; total: number }>(
      `/memories${kind ? `?kind=${kind}` : ""}`,
    ),
  remember: (text: string) =>
    request<{ items: MemoryEntry[]; total: number }>("/memories", {
      method: "POST",
      body: JSON.stringify({ text }),
    }),
  deleteMemory: (id: string) =>
    request<void>(`/memories/${id}`, { method: "DELETE" }),

  listCorpora: () => request<{ items: CorpusOut[] }>("/knowledge/corpora"),
  ingest: (body: Record<string, unknown>) =>
    request<{ document_id: string; chunks: number }>("/knowledge/ingest", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  searchKnowledge: (q: string, corpus?: string) =>
    request<{ items: SearchHitOut[] }>(
      `/knowledge/search?q=${encodeURIComponent(q)}${corpus ? `&corpus=${encodeURIComponent(corpus)}` : ""}`,
    ),
  deleteDocument: (id: string) =>
    request<void>(`/knowledge/documents/${id}`, { method: "DELETE" }),
};
