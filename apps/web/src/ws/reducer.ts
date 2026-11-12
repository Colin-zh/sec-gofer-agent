/** 流式帧 → 消息列表的归并。
 *
 * 契约见 `docs/notes/SecGoferWeb/chat.md`：
 *
 *   run_start        → 新建 streaming buffer（并清掉乐观追加的用户消息）
 *   text_delta       → buffer.text += data
 *   reasoning_delta  → buffer.steps 里累积一段「思考」
 *   tool_start/end   → buffer.steps 里增改一条「工具」
 *   message_end      → buffer 压成一条 entry（**带 process + duration**）
 *   run_end          → 清 buffer，触发一次 REST 对账
 *
 * **只在 `run_end` 时 invalidate** —— 每收到一个 delta 就重拉会让一次 run
 * 产生几十次请求。
 */

import type {
  MessageOut,
  PendingApproval,
  ProcessStep,
  ServerFrame,
} from "../api/types";

export interface StreamBuffer {
  runId: string;
  text: string;
  /** 前端的「过程」：思考片段和工具调用按发生顺序排列。 */
  steps: ProcessStep[];
  /** 当前累积的思考文本（连续多个 `reasoning_delta` 合成一段）。 */
  reasoning: string;
  startedAt: number;
  handoffs: { from: string; to: string }[];
}

export interface ChatState {
  /** 已确认的消息（来自 REST 或已 message_end 的流） */
  entries: MessageOut[];
  /** 刚提交、还没被服务端确认的用户消息（乐观渲染）。
   *
   * **是数组**：steer / followup 可以在同一轮里追加多条。 */
  pendingUsers: MessageOut[];
  /** 正在生成的那条 */
  streaming: StreamBuffer | null;
  /** 待审批（`approval_required` 帧） */
  pending: PendingApproval[];
  /** 最近一次 `run_end` 的错误 */
  error: string | null;
}

export const emptyChat: ChatState = {
  entries: [],
  pendingUsers: [],
  streaming: null,
  pending: [],
  error: null,
};

export type ChatAction =
  | { kind: "hydrate"; entries: MessageOut[]; pending: PendingApproval[] }
  | { kind: "frame"; frame: ServerFrame }
  /** 提交时立刻把用户消息画出来，别等 REST 回来 */
  | { kind: "optimisticUser"; text: string }
  | { kind: "clearError" };

function newBuffer(runId: string): StreamBuffer {
  return {
    runId,
    text: "",
    steps: [],
    reasoning: "",
    startedAt: Date.now(),
    handoffs: [],
  };
}

/** 把累计的思考收尾进 steps（转换到工具或消息结束时调用）。 */
function flushReasoning(buffer: StreamBuffer): StreamBuffer {
  if (!buffer.reasoning.trim()) return buffer;
  const step: ProcessStep = {
    kind: "reasoning",
    label: buffer.reasoning,
    detail: "",
    tool_use_id: null,
    is_error: false,
  };
  return { ...buffer, steps: [...buffer.steps, step], reasoning: "" };
}

/** buffer → 一条 assistant 消息（带过程记录）。 */
function flushBuffer(
  buffer: StreamBuffer,
  durationMs: number | null,
  timestamp: number | null,
) {
  const settled = flushReasoning(buffer);
  if (!settled.text.trim() && settled.steps.length === 0) return null;
  const message: MessageOut = {
    id: `stream-${settled.runId}-${timestamp ?? Date.now()}`,
    parent_id: null,
    role: "assistant",
    text: settled.text,
    timestamp: (timestamp ?? Date.now()) / 1000,
    process: settled.steps,
    duration_ms: durationMs ?? Date.now() - settled.startedAt,
  };
  return message;
}

export function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.kind) {
    case "hydrate":
      return {
        ...state,
        entries: action.entries,
        pending: action.pending,
        error: null,
        // REST 已经包含这些消息 → 乐观副本全部撤掉
        pendingUsers: [],
      };

    case "optimisticUser":
      return {
        ...state,
        pendingUsers: [
          ...state.pendingUsers,
          {
            id: `local-${Date.now()}-${state.pendingUsers.length}`,
            parent_id: null,
            role: "user",
            text: action.text,
            timestamp: Date.now() / 1000,
            process: [],
          },
        ],
        error: null,
      };

    case "clearError":
      return { ...state, error: null };

    case "frame":
      return applyFrame(state, action.frame);

    default:
      return state;
  }
}

function applyFrame(state: ChatState, frame: ServerFrame): ChatState {
  switch (frame.type) {
    case "run_start":
      return {
        ...state,
        streaming: newBuffer(frame.run_id),
        pending: [],
        error: null,
      };

    case "text_delta": {
      // 双保险：REST 触发的 run 可能让 `run_start` 迟到（甚至缺失），
      // 这时按帧里的 run_id 现建一个 buffer，而不是把 delta 丢掉。
      const buffer = state.streaming ?? newBuffer(frame.run_id);
      if (buffer.runId !== frame.run_id) return state;
      // 文本一到，之前的思考就该收尾（过程组按「思考 → 工具 → 文本」分段）
      const settled = flushReasoning(buffer);
      return {
        ...state,
        streaming: { ...settled, text: settled.text + frame.data },
      };
    }

    case "reasoning_delta": {
      const buffer = state.streaming ?? newBuffer(frame.run_id);
      if (buffer.runId !== frame.run_id) return state;
      // **不要**在这里清 `pendingUser`：REST 对账要等到 `run_end`，
      // 提前清会让用户消息在整个 run 期间从界面上消失（实测过）。
      return {
        ...state,
        streaming: { ...buffer, reasoning: buffer.reasoning + frame.data },
      };
    }

    case "tool_start": {
      const buffer = flushReasoning(state.streaming ?? newBuffer(frame.run_id));
      if (buffer.runId !== frame.run_id) return state;
      // `detail` 由 server 用 SDK 的 `preview_args` 算好（和历史消息同一份逻辑）
      const detail = frame.detail ?? "";
      return {
        ...state,
        streaming: {
          ...buffer,
          steps: [
            ...buffer.steps,
            {
              kind: "tool",
              label: frame.name,
              detail,
              tool_use_id: frame.tool_use_id,
              is_error: false,
            },
          ],
        },
      };
    }

    case "tool_end": {
      const buffer = state.streaming;
      if (!buffer || buffer.runId !== frame.run_id) return state;
      const steps = [...buffer.steps];
      const index = steps.findIndex(
        (step) =>
          step.kind === "tool" && step.tool_use_id === frame.tool_use_id,
      );
      const target = index >= 0 ? steps[index] : undefined;
      if (target) {
        steps[index] = {
          ...target,
          detail: [target.detail, frame.preview].filter(Boolean).join(" → "),
          is_error: frame.is_error,
        };
      }
      return { ...state, streaming: { ...buffer, steps } };
    }

    case "handoff": {
      const buffer = state.streaming ?? newBuffer(frame.run_id);
      if (buffer.runId !== frame.run_id) return state;
      return {
        ...state,
        streaming: {
          ...buffer,
          handoffs: [
            ...buffer.handoffs,
            { from: frame.from_agent, to: frame.to_agent },
          ],
        },
      };
    }

    case "message_end": {
      const buffer = state.streaming;
      if (!buffer) return state;
      const message = flushBuffer(buffer, null, frame.timestamp ?? null);
      return {
        ...state,
        entries: message ? [...state.entries, message] : state.entries,
        streaming: newBuffer(buffer.runId),
      };
    }

    case "approval_required":
      return { ...state, pending: frame.pending, streaming: null };

    case "run_end": {
      // 兜底：没有 message_end 就结束的 run（纯工具调用 / 出错）也要落一条记录
      const leftover = state.streaming
        ? flushBuffer(state.streaming, frame.duration_ms ?? null, null)
        : null;
      const entries = leftover ? [...state.entries, leftover] : state.entries;
      return {
        ...state,
        entries: stampDuration(
          entries,
          frame.run_id,
          frame.duration_ms ?? null,
        ),
        streaming: null,
        error: frame.error ?? null,
      };
    }

    case "error":
      return { ...state, error: frame.message };

    case "usage":
    case "pong":
      return state;

    default:
      return state;
  }
}

/** 把 `run_end.duration_ms` 贴到这次 run 产生的那些消息上。 */
function stampDuration(
  entries: MessageOut[],
  runId: string,
  durationMs: number | null,
): MessageOut[] {
  if (durationMs === null) return entries;
  return entries.map((entry) =>
    entry.id.startsWith(`stream-${runId}-`)
      ? { ...entry, duration_ms: durationMs }
      : entry,
  );
}
