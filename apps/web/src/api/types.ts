/** 与 server 的类型契约。
 *
 * **只在 OpenAPI 之外的东西手写**：
 *
 * | 来源 | 用什么 |
 * | --- | --- |
 * | REST 请求 / 响应 | `schema.gen.ts`（`openapi-typescript` 从 `/openapi.json` 生成） |
 * | WS 帧 | 本文件（帧不是 OpenAPI 概念） |
 * | UI 自己的状态 | 本文件 |
 *
 * 重新生成：`make types`（或 `npm run types`）。
 */

import type { components } from "./schema.gen";

type S = components["schemas"];

export type AgentSummary = S["AgentSummaryOut"];
export type AgentDetail = S["AgentDetailOut"];
export type ToolOut = S["ToolOut"];
export type McpServer = S["McpServerOut"];
export type TraceOut = S["TraceOut"];
export type TraceDetail = S["TraceDetailOut"];
export type SpanOut = S["SpanOut"];
export type ScoreOut = S["ScoreOut"];
export type CommentOut = S["CommentOut"];
export type ScoreType = "NUMERIC" | "BOOLEAN" | "CATEGORICAL";
export type TraceStats = {
  runs: number;
  p50_ms: number | null;
  p95_ms: number | null;
  error_rate: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  warns?: number;
};
export interface TraceFacets {
  users: Record<string, number>;
  status: Record<string, number>;
  kinds: Record<string, number>;
  total: number;
}

export interface TraceQuery {
  sessionId?: string;
  userId?: string;
  status?: "ok" | "error";
  since?: number;
  limit?: number;
}
export type MemoryEntry = S["MemoryEntryOut"];
export type CorpusOut = S["CorpusOut"];
export type SearchHitOut = S["SearchHitOut"];

export type UserOut = Schema["UserOut"];
export type GuardrailOut = Schema["GuardrailOut"];

/** 「+ 新建护栏」选择器的条目（`/guardrails/specs`）。 */
export interface GuardrailSpec {
  validator: string;
  title: string;
  summary: string;
  is_llm: boolean;
  on: string[];
  param_count: number;
}
export type GuardrailParam = Schema["ParamOut"];
export type DocumentOut = Schema["DocumentOut"];
export type ChunkOut = Schema["ChunkOut"];

/** `GET /commands` 的项（server 侧是手写的 Pydantic 模型，不在 components 里按名导出）。 */
export interface CommandOut {
  name: string;
  title: string;
  description: string;
  shortcut: string;
}

type Schema = components["schemas"];

// ── REST（生成，勿手改）────────────────────────────────

export type SessionSummary = Schema["SessionSummaryOut"];
export type SessionList = Schema["SessionsOut"];
export type SessionDetail = Schema["SessionDetailOut"] & {
  /** 排队中的 steer 文本（server 实时汇报，刷新后重建排队栏） */
  pending_steering: string[];
  /** 排队中的 followup 文本 */
  pending_follow_ups: string[];
};
export type MessageOut = Omit<Schema["MessageOut"], "stop_reason"> & {
  /** 这段回复期间触发的护栏（`guardrail` 帧）。**只在流式期有**，
   *  DB 里不存 —— 刷新后看不到（要事后查请看 `/api/guardrails` 的计数）。 */
  guardrails?: GuardrailHit[];
  /** 这条 assistant 怎么结束的（`stop` / `max_steps` …）。
   *  **历史上老消息没有这个字段**，所以是可选的。 */
  stop_reason?: string;
  /** 交接说明（`metadata.sec.handoff`）：`{from, to}`。只有交接产生的 user 消息有。 */
  handoff?: { from: string; to: string } | null;
};

/** 一次护栏触发。 */
export interface GuardrailHit {
  /** 哪个实例（`local@BanList@2`） */
  instance_id?: string;
  validator: string;
  on: string;
  /** `fix` / `reject` / `refrain` / `ask` / `noop` */
  action: string;
  reason: string;
  /** `fix` 时内容是否真的变了。 */
  changed: boolean;
}
export type ProcessStep = Schema["ProcessStepOut"] & {
  /** 委派目标 agent 名（as_tool 委派的工具步骤才有）。 */
  delegate_to?: string | null;
};
export type PendingApproval = Schema["PendingOut"];
export type RunStarted = Schema["RunStartedOut"];
export type FeedbackOut = Schema["FeedbackOut"];
export type ApprovalRule = Schema["RuleOut"];
/** server 侧是 `Literal[...]`，inline 在 `FeedbackBody` 里（不是独立 schema） */
export type FeedbackReason =
  "wrong_fact" | "off_topic" | "too_verbose" | "tool_misuse" | "other";

// ── REST 的收窄（server 侧是 `str`，前端要 union 才能穷举）──

export type SessionStatus =
  "idle" | "running" | "waiting_input" | "done" | "failed" | "cancelled";

export type Rating = "up" | "down";

// ── WS 帧（不是 OpenAPI 概念，手写）──────────────────────

export type ServerFrame =
  | { type: "run_start"; run_id: string; session_id: string }
  | { type: "text_delta"; run_id: string; data: string }
  | { type: "reasoning_delta"; run_id: string; data: string }
  | {
      type: "turn_start";
      run_id: string;
      turn: number;
      input: string;
    }
  | {
      type: "turn_steering";
      run_id: string;
      turn: number;
      text: string;
    }
  | {
      type: "delegate_start";
      run_id: string;
      agent: string;
    }
  | {
      type: "message_end";
      run_id: string;
      stop_reason: string;
      timestamp?: number;
    }
  | {
      type: "tool_start";
      run_id: string;
      tool_use_id: string;
      name: string;
      arguments: Record<string, unknown>;
      /** 参数摘要（server 用 SDK 的 `preview_args` 算） */
      detail?: string;
    }
  | {
      type: "tool_end";
      run_id: string;
      tool_use_id: string;
      is_error: boolean;
      preview: string;
    }
  | { type: "handoff"; run_id: string; from_agent: string; to_agent: string }
  | {
      type: "guardrail";
      run_id: string;
      validator: string;
      on: string;
      action: string;
      reason: string;
      changed: boolean;
      /** 哪个实例（`BanList@2`） */
      instance_id?: string;
      /** `fix` 之后的新内容 —— 前端用它就地替换用户那条气泡 */
      text?: string;
    }
  | {
      type: "memory";
      run_id: string;
      /** `start` / `done` / `failed` */
      stage: string;
      /** `facts`（长期事实）/ `procedural`（程序记忆） */
      target: string;
      turns: number;
      detail: string;
    }
  | {
      type: "usage";
      run_id: string;
      input_tokens: number;
      output_tokens: number;
      cost_usd: number | null;
    }
  | { type: "approval_required"; run_id: string; pending: PendingApproval[] }
  | {
      type: "run_end";
      run_id: string;
      stop_reason: string;
      /** 整个 run 的墙钟耗时（服务端算的，比前端算的准） */
      duration_ms?: number | null;
      error?: string | null;
    }
  | { type: "error"; run_id?: string; message: string }
  | { type: "pong" };

export type ClientFrame =
  | { type: "send"; text: string; agent_id?: string }
  | { type: "cancel" }
  | {
      type: "approve";
      tool_use_id: string;
      arguments?: Record<string, unknown> | null;
    }
  | { type: "deny"; tool_use_id: string }
  | { type: "ping" };
