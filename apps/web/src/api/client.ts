/** fetch 包装：统一 baseURL、身份头、错误规整。 */

import type {
  AgentDetail,
  AgentSummary,
  ApprovalRule,
  ChunkOut,
  CommandOut,
  DocumentOut,
  GuardrailOut,
  GuardrailSpec,
  UserOut,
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
  TraceFacets,
  TraceQuery,
  ScoreOut,
  CommentOut,
  TraceStats,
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
      // `fetch` 的 header 只能是 ISO-8859-1：非 ASCII 的 user id（如中文名）会
      // 让 fetch 直接抛 `TypeError`（实测）。这里 `encodeURIComponent`，server
      // 侧 `current_user` 再 `unquote` 还原 —— 和 WS 的 `?user=` 保持一致。
      "X-Sec-User": encodeURIComponent(currentUser()),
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

  /** 一次性批准/拒绝全部挂起的工具（一条 assistant 里多把破坏性工具时用）。 */
  approveAll: (sessionId: string) =>
    request<RunStarted>(`/sessions/${sessionId}/approvals/approve-all`, {
      method: "POST",
      body: JSON.stringify({}),
    }),

  denyAll: (sessionId: string) =>
    request<RunStarted>(`/sessions/${sessionId}/approvals/deny-all`, {
      method: "POST",
      body: JSON.stringify({}),
    }),

  // ── 能力手册（docs/notes 只读）──
  manualTree: () =>
    request<{
      groups: {
        key: string;
        label: string;
        sections: {
          key: string;
          label: string;
          docs: { path: string; title: string; tags: string[]; status: string; module: string }[];
        }[];
      }[];
    }>("/manual/tree"),

  manualPage: (path: string) =>
    request<{
      path: string;
      /** 文件名（带 `.md`）；`title` 是文档自带的 H1 */
      filename: string;
      title: string;
      tags: string[];
      status: string;
      module: string;
      markdown: string;
      outline: { level: number; text: string }[];
    }>(`/manual/page?path=${encodeURIComponent(path)}`),

  manualSearch: (q: string) =>
    request<{ items: { path: string; title: string; status: string; snippet: string }[] }>(
      `/manual/search?q=${encodeURIComponent(q)}`,
    ),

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

  listGuardrails: () => request<{ items: GuardrailOut[] }>("/guardrails"),
  /** `id` 是**实例 id**（`BanList@1`），不是 validator 名 —— 同一个 validator
   *  可以有多条实例（挂不同事件 / 配不同参数）。 */
  patchGuardrail: (
    id: string,
    body: {
      enabled?: boolean;
      values?: Record<string, unknown>;
      on?: string[];
      on_fail?: string;
    },
  ) =>
    request<GuardrailOut>(`/guardrails/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  /** 可新建的 validator 清单（「+ 新建护栏」选择器用）。 */
  listGuardrailSpecs: () =>
    request<{ items: GuardrailSpec[] }>("/guardrails/specs"),
  /** 给同一个 validator 再加一个实例。 */
  createGuardrail: (validator: string) =>
    request<GuardrailOut>("/guardrails", {
      method: "POST",
      body: JSON.stringify({ validator }),
    }),
  deleteGuardrail: (id: string) =>
    request<void>(`/guardrails/${encodeURIComponent(id)}`, { method: "DELETE" }),

  listUsers: () => request<{ items: UserOut[] }>("/users"),
  deleteUser: (userId: string) =>
    request<{ user_id: string; sessions: number; memories: number; documents: number }>(
      `/users/${encodeURIComponent(userId)}`,
      { method: "DELETE" },
    ),

  listDocuments: (corpus?: string) =>
    request<{ items: DocumentOut[] }>(
      `/knowledge/documents${corpus ? `?corpus=${encodeURIComponent(corpus)}` : ""}`,
    ),
  listChunks: (documentId: string) =>
    request<{ document_id: string; items: ChunkOut[] }>(
      `/knowledge/documents/${documentId}/chunks`,
    ),

  listTraces: (query: TraceQuery = {}) => {
    const search = new URLSearchParams();
    if (query.sessionId) search.set("session_id", query.sessionId);
    if (query.userId) search.set("user_id", query.userId);
    if (query.status) search.set("status", query.status);
    if (query.since) search.set("since", String(query.since));
    search.set("limit", String(query.limit ?? 50));
    return request<{ items: TraceOut[] }>(`/traces?${search.toString()}`);
  },
  /** 顶部 5 个统计卡 */
  traceStats: (query: { userId?: string; since?: number; sessionId?: string } = {}) => {
    const search = new URLSearchParams();
    if (query.userId) search.set("user_id", query.userId);
    if (query.since) search.set("since", String(query.since));
    if (query.sessionId) search.set("session_id", query.sessionId);
    return request<TraceStats>(`/traces/stats?${search.toString()}`);
  },
  /** 筛选下拉：出现过 trace 的用户 */
  traceUsers: () => request<{ items: string[] }>("/traces/users"),
  /** 打分（NUMERIC / BOOLEAN / CATEGORICAL） */
  listScores: (query: { traceId?: string; spanId?: string } = {}) => {
    const search = new URLSearchParams();
    if (query.traceId) search.set("trace_id", query.traceId);
    if (query.spanId) search.set("span_id", query.spanId);
    return request<{ items: ScoreOut[] }>(`/scores?${search.toString()}`);
  },
  createScore: (body: {
    trace_id: string;
    span_id?: string | null;
    name: string;
    data_type: string;
    value?: number | null;
    string_value?: string | null;
    comment?: string;
  }) =>
    request<ScoreOut>("/scores", { method: "POST", body: JSON.stringify(body) }),
  deleteScore: (id: string) =>
    request<void>(`/scores/${id}`, { method: "DELETE" }),

  listComments: (query: { traceId?: string; spanId?: string } = {}) => {
    const search = new URLSearchParams();
    if (query.traceId) search.set("trace_id", query.traceId);
    if (query.spanId) search.set("span_id", query.spanId);
    return request<{ items: CommentOut[] }>(`/comments?${search.toString()}`);
  },
  createComment: (body: { trace_id: string; span_id?: string | null; text: string }) =>
    request<CommentOut>("/comments", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  deleteComment: (id: string) =>
    request<void>(`/comments/${id}`, { method: "DELETE" }),

  /** 筛选面板：每组选项 + 命中计数 */
  traceFacets: (query: { since?: number } = {}) =>
    request<TraceFacets>(
      `/traces/facets${query.since ? `?since=${query.since}` : ""}`,
    ),
  /** 中栏顶部柱状图 */
  traceHistogram: (query: { since?: number; buckets?: number } = {}) => {
    const search = new URLSearchParams();
    if (query.since) search.set("since", String(query.since));
    search.set("buckets", String(query.buckets ?? 24));
    return request<{ items: { start: number; count: number }[] }>(
      `/traces/histogram?${search.toString()}`,
    );
  },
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
