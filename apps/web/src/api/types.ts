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
export type MemoryEntry = S["MemoryEntryOut"];
export type CorpusOut = S["CorpusOut"];
export type SearchHitOut = S["SearchHitOut"];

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
export type SessionDetail = Schema["SessionDetailOut"];
export type MessageOut = Schema["MessageOut"];
export type ProcessStep = Schema["ProcessStepOut"];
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
