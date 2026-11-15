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
  GuardrailHit,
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
  /** as_tool 委派的子 agent（`delegate_start` 帧） */
  delegates: string[];
  /** 这段回复期间触发的护栏（`guardrail` 帧）。 */
  guardrails: GuardrailHit[];
}

/** 一条已提交、还排队在 run 里没被处理的 steer / followup。 */
export interface QueuedInput {
  id: string;
  mode: "steer" | "followup";
  text: string;
}

export interface ChatState {
  /** 已确认的消息（来自 REST 或已 message_end 的流） */
  entries: MessageOut[];
  /** 刚提交、还没被服务端确认的用户消息（乐观渲染）。
   *
   * **是数组**：steer / followup 可以在同一轮里追加多条。
   * `atIndex` = 提交那一刻的 `entries.length` —— 渲染时按它插，
   * 否则会追加到末尾、**跑到它触发的 assistant 之后**（实测：流式中一瞬
   * 「处理过程」出现在用户输入上方）。 */
  pendingUsers: (MessageOut & { atIndex: number; baselineUsers: number })[];
  /** 正在生成的那条 */
  streaming: StreamBuffer | null;
  /** 待审批（`approval_required` 帧） */
  pending: PendingApproval[];
  /** 排队中的 steer / followup（输入栏上方的提示栏用） */
  queued: QueuedInput[];
  /** 最近一次 `run_end` 的错误 */
  error: string | null;
  /** 正文出完后还在整理记忆（`memory` 帧）。
   *
   * **不能挂 `streaming`**：`message_end` 已经把 buffer 压成 entry 并清空了，
   * 那时再收到 memory 帧会凭空多出一个空 assistant 行。
   *
   * `stage` 用来区分两个阶段：`running`（正在调模型抽取）→ `settling`
   * （抽取完了，run 还在收尾）。不区分的话那个十几秒的窗口会显示「思考中…」。
   */
  memory: { target: string; turns: number; stage: "running" | "settling" } | null;
}

/** `stop_reason` → 给用户看的一句话（`stop` 正常结束返回 null）。 */
function stopNotice(reason: string | undefined | null): string | null {
  if (!reason || reason === "stop") return null;
  if (reason === "max_steps") {
    return "已达到最大步数，回答没有写完。可以调大 agent 的 max_steps，或把任务拆小一点。";
  }
  if (reason === "blocked") return "这条消息被护栏拦下了。";
  if (reason === "refrain") return "护栏判定不该回答这条消息。";
  if (reason === "cancelled" || reason === "cancel") return null; // 用户自己停的
  if (reason === "tool_use") return "模型停在工具调用上，没有产出最终回答。";
  return `run 以 ${reason} 结束`;
}

export const emptyChat: ChatState = {
  entries: [],
  pendingUsers: [],
  streaming: null,
  pending: [],
  queued: [],
  error: null,
  memory: null,
};

export type ChatAction =
  | {
      kind: "hydrate";
      entries: MessageOut[];
      pending: PendingApproval[];
      /** `true` = 保留 REST 里还没出现的那条用户消息（`reload()` 用）。 */
      keepPending?: boolean;
      /** 排队中的 steer 文本（server 实时汇报） */
      pendingSteering?: string[];
      /** 排队中的 followup 文本 */
      pendingFollowUps?: string[];
    }
  | { kind: "frame"; frame: ServerFrame }
  /** 提交时立刻把用户消息画出来，别等 REST 回来 */
  | { kind: "optimisticUser"; text: string }
  /** steer / followup 在 run 激活时是「排队」语义，进提示栏 */
  | { kind: "queue"; mode: "steer" | "followup"; text: string }
  | { kind: "clearError" };

function newBuffer(runId: string): StreamBuffer {
  return {
    runId,
    text: "",
    steps: [],
    reasoning: "",
    startedAt: Date.now(),
    handoffs: [],
    delegates: [],
    guardrails: [],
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
    running: false,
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
    guardrails: settled.guardrails,
    duration_ms: durationMs ?? Date.now() - settled.startedAt,
  };
  return message;
}

export function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.kind) {
    case "hydrate": {
      // **不能无条件清空**：`POST /messages` 一返回 run 就在后台跑，而
      // `GET /sessions/{id}` 那一刻可能还看不到刚发的 user 消息（写入和 run
      // 启动是异步的）。全清会让用户消息在整个流式期间从界面上消失（实测）。
      //
      // **也不能按正文对账**：`input` 挂载点的护栏会把用户输入 `fix` 掉
      // （「这里有违禁词」→「这里有***」），改后的文本永远匹配不上原文 →
      // 乐观副本撤不掉，界面上同一条消息出现两遍（原文 + 改后）。
      //
      // 用**基线增量**：每条乐观消息记了自己提交时 entries 里有几条 user，
      // REST 里 user 数超过该基线 = 它已落库 → 撤掉；否则保留。
      const userCount = action.entries.filter((m) => m.role === "user").length;
      const kept = action.keepPending
        ? state.pendingUsers.filter((item) => userCount <= (item.baselineUsers ?? 0))
        : [];
      return {
        ...state,
        entries: action.entries,
        pending: action.pending,
        pendingUsers: kept,
        // 从 server 实时汇报重建排队栏：steer 在前、followup 在后
        queued: [
          ...(action.pendingSteering ?? []).map((text, index) => ({
            id: `steer-${index}-${text}`,
            mode: "steer" as const,
            text,
          })),
          ...(action.pendingFollowUps ?? []).map((text, index) => ({
            id: `followup-${index}-${text}`,
            mode: "followup" as const,
            text,
          })),
        ],
        // **切换会话时必须丢掉上一个会话的流式 buffer**：`ChatPage` 在
        // `/chat/:id` 之间是同一个组件，`streaming` 留着的话顶栏会一直显示
        // 「生成中」——用户以为「所有会话都在生成」（实测反馈）。
        // 同一会话的 `run_end` 后 `reload()` 里 `streaming` 本来就是 null，无副作用。
        streaming: null,
        memory: null,
        error: null,
      };
    }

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
            // **记下提交那一刻的 entries 长度**：它是「这条用户消息该插在哪」。
            // 流式期间 `entries` 只会在末尾追加 assistant（message_end），
            // 所以按这个下标插就能保证「用户消息永远在它触发的回复之前」。
            atIndex: state.entries.length,
            // **对账基线**：提交时 entries 里已经有几条 user。REST 带回来的
            // user 数超过这个基线 = 本轮那条已经落库了 → 撤掉乐观副本。
            // 用绝对条数会误伤：上一轮 1 条 user 时，本轮乐观副本会被当成
            // 「已确认」直接切掉（实测：用户输入整段不显示，AI 就开跑了）。
            baselineUsers: state.entries.filter((m) => m.role === "user").length,
          },
        ],
        error: null,
      };

    case "queue":
      return {
        ...state,
        queued: [
          ...state.queued,
          {
            id: `queue-${Date.now()}-${state.queued.length}`,
            mode: action.mode,
            text: action.text,
          },
        ],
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

    case "turn_start": {
      // turn 1 = 初始 task；turn > 1 = followup（或兑底的 steer）被消费：
      // 摘掉排队栏对应那条，并把它落进对话（作为 user 消息）。
      if (frame.turn <= 1) return state;
      const followupIndex = state.queued.findIndex((q) => q.mode === "followup");
      if (followupIndex >= 0) {
        const item = state.queued[followupIndex];
        if (!item) return state;
        const message: MessageOut = {
          id: `followup-${frame.turn}-${Date.now()}`,
          parent_id: null,
          role: "user",
          text: frame.input || item.text,
          timestamp: Date.now() / 1000,
          process: [],
        };
        return {
          ...state,
          queued: state.queued.filter((_, index) => index !== followupIndex),
          entries: [...state.entries, message],
        };
      }
      // 兑底：turn 的 task 是 steer（steer 到达太晚，被当成新 turn 的 task）
      const steerIndex = state.queued.findIndex((q) => q.mode === "steer");
      if (steerIndex >= 0) {
        const item = state.queued[steerIndex];
        if (!item) return state;
        const message: MessageOut = {
          id: `steer-turn-${frame.turn}-${Date.now()}`,
          parent_id: null,
          role: "user",
          text: frame.input || item.text,
          timestamp: Date.now() / 1000,
          process: [],
        };
        return {
          ...state,
          queued: state.queued.filter((_, index) => index !== steerIndex),
          entries: [...state.entries, message],
        };
      }
      return state;
    }

    case "turn_steering": {
      // steer 被消费：摘掉排队栏第一条 steer，并把它落进对话（作为 user 消息）。
      const index = state.queued.findIndex((q) => q.mode === "steer");
      if (index < 0) return state;
      const item = state.queued[index];
      if (!item) return state;
      const message: MessageOut = {
        id: `steer-${frame.turn}-${Date.now()}`,
        parent_id: null,
        role: "user",
        text: frame.text || item.text,
        timestamp: Date.now() / 1000,
        process: [],
      };
      return {
        ...state,
        queued: state.queued.filter((_, itemIndex) => itemIndex !== index),
        entries: [...state.entries, message],
      };
    }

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
              running: true,
            },
          ],
        },
      };
    }

    case "tool_end": {
      // 结果到了 → 这一条不再是「执行中」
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
          running: false,
        };
      }
      return { ...state, streaming: { ...buffer, steps } };
    }

    case "memory": {
      // `done` / `failed` 之后就不再显示，只留 `start` 那段时间
      // `done` / `failed` 之后**不清空，降级成 settling** —— 那时 run 还要
      // 走收尾（flush / 状态改回 idle），这十几秒不该显示「思考中…」。
      return {
        ...state,
        memory:
          frame.stage === "start"
            ? { target: frame.target, turns: frame.turns, stage: "running" }
            : { target: frame.target, turns: frame.turns, stage: "settling" },
      };
    }

    case "guardrail": {
      // **用户输入被 `fix` 改写时，就地换掉待确认气泡**：
      // 用户提交完立刻看到「实际发给模型的是什么」，不用等 run_end 再拉 DB。
      if (frame.on === "input" && frame.changed && frame.text) {
        const users = [...state.pendingUsers];
        const lastIndex = users.length - 1;
        if (lastIndex >= 0) {
          const target = users[lastIndex];
          if (target) {
            users[lastIndex] = { ...target, text: frame.text };
          }
        }
        const buffer = state.streaming ?? newBuffer(frame.run_id);
        return {
          ...state,
          pendingUsers: users,
          streaming: {
            ...buffer,
            guardrails: [
              ...buffer.guardrails,
              {
                validator: frame.validator,
                on: frame.on ?? "",
                action: frame.action,
                reason: frame.reason,
                changed: frame.changed,
                instance_id: frame.instance_id ?? "",
              },
            ],
          },
        };
      }
      const buffer = state.streaming ?? newBuffer(frame.run_id);
      if (buffer.runId !== frame.run_id) return state;
      return {
        ...state,
        streaming: {
          ...buffer,
          guardrails: [
            ...buffer.guardrails,
            {
              validator: frame.validator,
              on: frame.on,
              action: frame.action,
              reason: frame.reason,
              changed: frame.changed,
            },
          ],
        },
      };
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

    case "delegate_start": {
      const buffer = state.streaming ?? newBuffer(frame.run_id);
      if (buffer.runId !== frame.run_id) return state;
      if (buffer.delegates.includes(frame.agent)) return state;
      return {
        ...state,
        streaming: { ...buffer, delegates: [...buffer.delegates, frame.agent] },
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
        // 记忆整理提示要收掉：`memory done` 帧可能比 `run_end` 早/晚到，
        // 这里兜底清一次，否则状态条会一直挂着（实测：第二轮结束还在转）
        memory: null,
        pendingUsers: [],
        queued: [],
        // **正常结束的几种「没答完」**要显式说 —— 否则用户只看到模型突然
        // 不说话了（实测：「max_steps」时整轮没有任何提示）
        error: frame.error ?? stopNotice(frame.stop_reason),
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
