/** 聊天页：REST 首屏 + WS 增量 + 内联审批 + 点赞点踩。
 *
 * 契约见 `docs/notes/SecGoferWeb/chat.md`。
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";
import { useNavigate, useParams } from "react-router-dom";

import { api } from "../api/client";
import type {
  FeedbackOut,
  PendingApproval,
  Rating,
  SessionDetail,
} from "../api/types";
import { ApprovalCard } from "../components/ApprovalCard";
import { Icon } from "../components/Icon";
import { IconButton } from "../components/IconButton";
import { MessageList } from "../components/MessageList";
import { SessionSocket } from "../ws/connection";
import { statusLabel } from "../ui/labels";
import { useLayout } from "../ui/layout";
import { SessionChips, type DraftConfig } from "../components/SessionChips";
import { copyText } from "../ui/clipboard";
import { rememberSession } from "../ui/last_session";
import { chatReducer, emptyChat, type QueuedInput, type StreamBuffer } from "../ws/reducer";

/** 发送方式（对齐 desktop 的三个修饰键组合）。 */
export type SendMode = "replace" | "steer" | "followup";

/** 按钮文字（desktop 的 `_update_send_button`） */
const SEND_MODE_LABEL: Record<SendMode, string> = {
  replace: "发送",
  steer: "引导",
  followup: "追加",
};

/** 下拉里的完整说明（desktop 的 `send_menu`） */
const SEND_MODE_MENU: Record<SendMode, string> = {
  replace: "停止当前后发送",
  steer: "steer · 引导当前任务",
  followup: "followup · 排队追加",
};

const SEND_MODE_TITLE: Record<SendMode, string> = {
  replace: "⌘/Ctrl+Enter 发送",
  steer: "⌘/Ctrl+Shift+Enter 引导当前任务",
  followup: "⌘/Ctrl+Alt+Enter 排队追加",
};

/**
 * `Enter` = **换行**（desktop 就是这样：裸 Enter 交给 QTextEdit 插换行）。
 *
 * | 按键 | 动作 |
 * | --- | --- |
 * | `Ctrl/Cmd + Enter` | 发送（停止当前后发送） |
 * | `Ctrl/Cmd + Shift + Enter` | steer · 引导当前任务 |
 * | `Ctrl/Cmd + Alt + Enter` | followup · 排队追加 |
 * | `Enter` | 换行 |
 *
 * **IME 保护**：中文/日文输入法组合期间按 Enter 是「选词」，不是发送。
 * `isComposing` 为真时必须放行给输入法（`keyCode === 229` 是 Safari 的老写法）。
 * macOS 同时接受 `metaKey`，因为那里的 Control 键不顺手。
 */
function sendModeOf(
  event: React.KeyboardEvent<HTMLTextAreaElement>,
): SendMode | null {
  if (event.key !== "Enter") return null;
  const native = event.nativeEvent;
  if (native.isComposing || native.keyCode === 229) return null;
  if (!event.ctrlKey && !event.metaKey) return null; // 裸 Enter → 换行
  if (event.shiftKey) return "steer";
  if (event.altKey) return "followup";
  return "replace";
}

interface FeedbackEntry {
  /** `""` = 只标记没评价（server 用空串，不是 null） */
  rating: Rating | "";
  marked: boolean;
}

/** 排队中的 steer / followup：叠成「输入栏」堆在真正输入框上方，run 处理完自动摘掉。 */
function QueueBar({ items }: { items: QueuedInput[] }) {
  if (items.length === 0) return null;
  return (
    <div className="queue-bar">
      {items.map((item) => (
        <div key={item.id} className="queue-row">
          <span className={`queue-tag ${item.mode}`}>
            {item.mode === "steer" ? "引导" : "追加"}
          </span>
          <span className="queue-text">{item.text}</span>
        </div>
      ))}
    </div>
  );
}

/** 一行「当前状态」，贴在 composer 上方（sticky）。**没有就完全不占位**。 */
function RunStatus({
  memory,
  streaming,
}: {
  memory: { target: string; turns: number; stage: "running" | "settling" } | null;
  streaming: StreamBuffer | null;
}) {
  const text = statusText(memory, streaming);
  if (!text) return null;
  return (
    <div className="run-status">
      <span className="memory-spinner" />
      <span>{text}</span>
    </div>
  );
}

/** 优先「整理记忆」→「调工具」→「思考中」；正文在流就不打扰。 */
function statusText(
  memory: { target: string; turns: number; stage: "running" | "settling" } | null,
  streaming: StreamBuffer | null,
): string | null {
  if (memory) {
    if (memory.stage === "settling") return "正在收尾…";
    const label = memory.target === "procedural" ? "技能" : "事实";
    const count = memory.turns > 0 ? ` ${memory.turns} 轮` : "";
    return `正在整理${label}记忆${count}…`;
  }
  if (!streaming) return null;
  const last = streaming.steps.at(-1);
  if (last?.kind === "tool" && last.running) return `正在调用 ${last.label}…`;
  if (!streaming.text.trim()) return "思考中…";
  return null;
}

export function ChatPage() {
  const { sessionId = "" } = useParams();
  /** `/chat/new` = 草稿：**不建会话**，第一次提交时才落库。 */
  const isDraft = sessionId === "new";

  // 记下「最后在看的会话」，占位页的「返回对话」用它跳回来
  useEffect(() => {
    rememberSession(sessionId);
  }, [sessionId]);
  const navigate = useNavigate();
  const { sidebarOpen, toggleSidebar } = useLayout();
  const [state, dispatch] = useReducer(chatReducer, emptyChat);
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [input, setInput] = useState("");
  // entry_id → { rating, marked }。两个维度分开存：只标记不该清掉赞踩。
  const [feedback, setFeedback] = useState<Record<string, FeedbackEntry>>({});
  const [busy, setBusy] = useState(false);
  //: `busy` 的**同步**版本。`useState` 在同一个事件循环里读到的还是旧值，
  //: 快速双击「发送」/「重新生成」会各起一个 run（实测：2 次输入产生 4 个 run）。
  const busyRef = useRef(false);
  /** 下拉里选中的发送模式（desktop 的 `_send_mode`） */
  const [sendMode, setSendMode] = useState<SendMode>("replace");
  /** 草稿态下改的会话级配置（agent / 记忆 / 知识），建会话时一次性 PATCH */
  const [draftConfig, setDraftConfig] = useState<DraftConfig>({});
  const [menuOpen, setMenuOpen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const socketRef = useRef<SessionSocket | null>(null);

  /** 让侧栏重新拉列表（新建 / fork / 跑完一轮后消息数变了）。 */
  /** 轻提示（2 秒自动消失）。复制 / 待接功能的说明都走它。 */
  const notify = useCallback((message: string) => {
    setToast(message);
    window.setTimeout(() => setToast(null), 2000);
  }, []);

  const doCopy = useCallback(
    async (text: string) => {
      const ok = await copyText(text);
      notify(ok ? "已复制" : "复制失败（浏览器拒绝剪贴板权限）");
    },
    [notify],
  );

  /** 通知侧栏刷新。带 `renamed` 时把「谁改成了什么名字」也传过去 ——
   *  聊天页据此**立刻**更新标题，不用等用户切页面。 */
  const notifySessions = useCallback((renamed?: { id: string; name: string }) => {
    window.dispatchEvent(
      new CustomEvent("sec:sessions-changed", { detail: renamed ?? null }),
    );
  }, []);

  const reload = useCallback(async () => {
    let body: SessionDetail;
    try {
      body = await api.getSession(sessionId);
    } catch (error) {
      // 会话不存在 = 删掉了 / 不属于当前用户（切换用户后 URL 还停在旧会话）
      // → 落回新对话，而不是把红字报错糊在页面上
      if (String(error).includes("session not found")) {
        navigate("/chat/new", { replace: true });
        return;
      }
      throw error;
    }
    setDetail(body);
    dispatch({
      kind: "hydrate",
      entries: body.messages,
      pending: body.pending_approval,
      // REST 里还没有的那条用户消息要留着，否则流式期间它整段消失
      keepPending: true,
      // 排队中的 steer / followup：刷新后据此重建排队栏
      pendingSteering: body.pending_steering ?? [],
      pendingFollowUps: body.pending_follow_ups ?? [],
    });
    const ratings = await api.listFeedback(sessionId);
    const saved: Record<string, FeedbackEntry> = {};
    for (const item of ratings) {
      saved[item.entry_id] = {
        rating: (item.rating || "") as Rating | "",
        marked: item.marked,
      };
    }
    setFeedback(saved);
  }, [sessionId]);

  // ① 首屏：REST 拉历史（草稿态没有可拉的东西）
  useEffect(() => {
    if (isDraft) {
      // **必须清空**：`/chat/{旧id}` → `/chat/new` 是同一个 Route，组件被复用，
      // reducer 里的 state 还留着旧会话的消息 —— 不重置的话「新对话」页
      // 显示的是刚删掉那些对话（实测）。
      setDetail(null);
      dispatch({ kind: "hydrate", entries: [], pending: [] });
      return;
    }
    if (!sessionId) return;
    void reload();
  }, [sessionId, isDraft, reload]);

  // ①b 改名同步：侧栏改名后这里要跟着变（两边任一边改都立刻生效）
  useEffect(() => {
    const onChanged = (event: Event) => {
      const renamed = (event as CustomEvent<{ id: string; name: string } | null>).detail;
      if (!renamed || renamed.id !== sessionId) return;
      // 已经叫这个名字了（就是本页刚改的）→ 不重复拉
      if (renamed.name === (detail?.name ?? "")) return;
      void reload();
    };
    window.addEventListener("sec:sessions-changed", onChanged);
    return () => window.removeEventListener("sec:sessions-changed", onChanged);
  }, [sessionId, detail?.name, reload]);

  // ② WS：连上后收增量；`run_end` 时对一次账
  useEffect(() => {
    if (!sessionId || isDraft) return;
    const socket = new SessionSocket(sessionId, {
      onFrame: (frame) => {
        dispatch({ kind: "frame", frame });
        if (frame.type === "run_end") {
          // 流式期间拿到的可能是简化版；最后和 DB 对一次
          void reload();
          notifySessions();
        }
      },
    });
    socketRef.current = socket;
    socket.connect();
    return () => {
      socket.close();
      socketRef.current = null;
    };
  }, [sessionId, isDraft, reload, notifySessions]);

  /**
   * 斜杠命令。**和 desktop 一样：命令是前端行为**，server 端没有执行器。
   *
   * 返回 `true` 表示「已消费掉这次输入」，不再当普通消息发出去。
   */
  const runCommand = useCallback(
    (text: string): boolean => {
      const [head, ...rest] = text.trim().split(/\s+/);
      const arg = rest.join(" ").trim();
      switch (head) {
        case "/new":
          navigate("/chat/new");
          return true;
        case "/stop":
          socketRef.current?.send({ type: "cancel" });
          return true;
        case "/help":
          navigate("/commands");
          return true;
        case "/steer":
        case "/followup":
          if (arg) {
            setSendMode(head === "/steer" ? "steer" : "followup");
            setInput(arg);
          }
          return true;
        default:
          return false;
      }
    },
    [navigate],
  );

  const send = useCallback(
    async (mode: SendMode = "replace") => {
      const text = input.trim();
      // **模式原样交给 server**，前端不猜「有没有 run」：
      //   生成中 → steer/followup 投进当前 run 的 mailbox
      //   空闲时 → server 投递失败，自动起一个新 run（行为同 replace）
      // 之前这里写成 `steering ? mode : "replace"`，导致空闲时选「引导/追加」
      // 请求体里全是 `replace` —— 用户看到的「选了没生效」就是这个。
      if (!text) return;
      // 斜杠命令优先：它是前端行为，不该变成一条普通消息
      if (text.startsWith("/") && runCommand(text)) {
        setInput("");
        return;
      }
      if (busyRef.current) return;
      busyRef.current = true;
      setBusy(true);
      setInput("");
      // steer / followup 在 run 激活时是「排队」语义：**先只进排队栏**，
      // 不直接进对话 —— 等真正被消费（`turn_steering` / `turn_start` 帧）时才
      // 在对话里体现出来。
      if (mode !== "replace" && state.streaming) {
        dispatch({ kind: "queue", mode, text });
      } else {
        // replace（或空闲时的 steer/followup → 起新 run）：立刻画出来
        dispatch({ kind: "optimisticUser", text });
      }

      try {
        if (isDraft) {
          // **新建会话只在第一次提交时发生**：否则每点一次「新对话」就在侧栏
          // 留一条空记录（用户实测抱怨过）。
          const { id } = await api.createSession();
          // 草稿态改过的配置（比如关掉记忆）在建完会话后补一次 PATCH ——
          // 之前草稿态点了没反应，只能建完会话再关（实测反馈）。
          if (Object.keys(draftConfig).length > 0) {
            await api.patchSession(id, draftConfig);
            setDraftConfig({});
          }
          notifySessions();
          await api.sendMessage(id, text, "replace");
          navigate(`/chat/${id}`, { replace: true });
          return;
        }
        // **不要 await reload()**：run 刚启动时 REST 只有 user 消息，
        // 重拉会覆盖本地 entries、造成「闪一下再流式」。追加全靠 WS 帧，
        // `run_end` 时再对账（见下面的 onFrame）。
        await api.sendMessage(sessionId, text, mode);
      } catch (error) {
        dispatch({
          kind: "frame",
          frame: { type: "error", message: String(error) },
        });
      } finally {
        busyRef.current = false;
        setBusy(false);
      }
    },
    [input, isDraft, navigate, notifySessions, sessionId, state.streaming],
  );

  const patch = useCallback(
    async (
      entryId: string,
      body: { rating?: Rating | null; marked?: boolean },
    ) => {
      const saved: FeedbackOut = await api.putFeedback(
        sessionId,
        entryId,
        body,
      );
      setFeedback((prev) => ({
        ...prev,
        [entryId]: {
          rating: (saved.rating || "") as Rating | "",
          marked: saved.marked,
        },
      }));
    },
    [sessionId],
  );

  /** 赞 / 踩互斥；再点一次同一个 = 取消。 */
  const rate = useCallback(
    (entryId: string, rating: Rating) => {
      const current = feedback[entryId]?.rating;
      void patch(entryId, { rating: current === rating ? null : rating });
    },
    [feedback, patch],
  );

  /** 标记是独立书签，不动赞踩。 */
  const mark = useCallback(
    (entryId: string) => {
      const marked = feedback[entryId]?.marked ?? false;
      void patch(entryId, { marked: !marked });
    },
    [feedback, patch],
  );

  /** 重新生成：服务端把 leaf 指回这条之前的 user 消息再跑。 */
  const retry = useCallback(
    async (entryId: string) => {
      // **重新生成会起一个新 run，但不写新的 user 消息** —— 之前这里没有
      // 任何防护，连点两下就是两个 run（用户看到「2 次输入 4 个 run」）。
      if (busyRef.current) return;
      busyRef.current = true;
      setBusy(true);
      try {
        await api.retryMessage(sessionId, entryId);
      } catch (error) {
        dispatch({
          kind: "frame",
          frame: { type: "error", message: String(error) },
        });
      } finally {
        busyRef.current = false;
        setBusy(false);
      }
    },
    [sessionId],
  );

  // 回落规则在 SDK（`display_name`），server 直接给 —— 前端不再自己算一遍
  const title = detail?.display_name ?? "新对话";

  /**
   * **分享 ≠ 复制**：
   *
   * | 操作 | 产物 | 用途 |
   * | --- | --- | --- |
   * | 复制 | 剪贴板里的**纯文本正文** | 粘到别处继续用 |
   * | 分享 | 下载一个 `.md` 文件（含会话标题、角色、时间） | 存档 / 发给别人 |
   *
   * desktop 的 `share` 也是「导出文件」（`_session_action("export", ...)`），
   * 之前两者都只是往剪贴板塞 Markdown —— 确实没有差别，是个设计缺陷。
   */
  const share = useCallback(
    (entry: { role: string; text: string; timestamp: number }) => {
      const who = entry.role === "user" ? "用户" : "助手";
      const when = new Date(entry.timestamp * 1000).toLocaleString();
      const body = `# ${title}\n\n**${who}** · ${when}\n\n${entry.text}\n`;
      const url = URL.createObjectURL(
        new Blob([body], { type: "text/markdown" }),
      );
      const link = document.createElement("a");
      link.href = url;
      link.download = `${title.slice(0, 24).replace(/[\\/:*?"<>|]/g, "_")}.md`;
      link.click();
      URL.revokeObjectURL(url);
      notify("已导出 Markdown 文件");
    },
    [notify, title],
  );

  const approve = useCallback(
    async (
      pending: PendingApproval,
      args: Record<string, unknown> | null,
      remember: "tool" | "exact" | null,
    ) => {
      setBusy(true);
      try {
        await api.approve(sessionId, pending.tool_use_id, args, remember);
        if (remember === "tool") {
          window.dispatchEvent(new CustomEvent("sec:rules-changed"));
        }
      } finally {
        setBusy(false);
      }
    },
    [sessionId],
  );

  /** 点击标题改名（desktop 的 `_rename_current_session`）。 */
  const rename = useCallback(async () => {
    const next = window.prompt(
      "对话名称（留空 = 回到默认）",
      detail?.name ?? "",
    );
    if (next === null) return;
    await api.renameSession(sessionId, next);
    await reload();
    // **改名后必须广播**：否则左侧边栏还显示旧名字（实测：标题改了、侧栏没动）
    notifySessions({ id: sessionId, name: next });
  }, [detail, sessionId, reload, notifySessions]);

  const copySessionId = useCallback(() => {
    void doCopy(sessionId);
  }, [doCopy, sessionId]);

  const fork = useCallback(
    async (entryId: string) => {
      const name = window.prompt("新分支的名字（可留空）", "");
      if (name === null) return;
      const { id } = await api.forkSession(sessionId, entryId, name);
      notifySessions();
      // 用 `navigate` 而不是 `location.assign`：整页刷新会丢掉侧栏滚动位置
      navigate(`/chat/${id}`);
    },
    [sessionId, navigate, notifySessions],
  );

  const deny = useCallback(
    async (pending: PendingApproval) => {
      setBusy(true);
      try {
        await api.deny(sessionId, pending.tool_use_id);
      } finally {
        setBusy(false);
      }
    },
    [sessionId],
  );

  /** 一次性处理全部挂起（一条 assistant 里多把破坏性工具时避免逐个点）。 */
  const approveAll = useCallback(async () => {
    setBusy(true);
    try {
      await api.approveAll(sessionId);
    } finally {
      setBusy(false);
    }
  }, [sessionId]);

  const denyAll = useCallback(async () => {
    setBusy(true);
    try {
      await api.denyAll(sessionId);
    } finally {
      setBusy(false);
    }
  }, [sessionId]);

  /**
   * **「停止」只在「正在跑 且 输入框为空」时出现**（desktop 的 `_update_send_button`）。
   *
   * 有输入内容时按钮仍是发送/引导/追加 —— 否则用户想「再发一条」时会误点停止。
   */
  const running = state.streaming !== null;
  const stopping = running && input.trim() === "";

  /** 发送按钮的主动作（desktop 的 `_primary_action`）。 */
  const primaryAction = useCallback(() => {
    if (stopping) {
      socketRef.current?.send({ type: "cancel" });
      return;
    }
    void send(sendMode);
  }, [sendMode, send, stopping]);

  const placeholder = useMemo(() => {
    const key = /mac/i.test(navigator.platform) ? "⌘" : "Ctrl";
    const shift = /mac/i.test(navigator.platform) ? "⇧" : "Shift";
    const alt = /mac/i.test(navigator.platform) ? "⌥" : "Alt";
    return `给助手发消息…\n\nEnter 换行 · ${key}+Enter 发送 · ${key}+${shift}+Enter 引导 · ${key}+${alt}+Enter 追加`;
  }, []);


  const statusText = useMemo(() => {
    if (state.streaming) return "生成中";
    if (state.pending.length > 0) return "等审批";
    return statusLabel(detail?.status ?? "idle");
  }, [state.streaming, state.pending, detail]);

  const statusTone = state.streaming
    ? "running"
    : state.pending.length > 0
      ? "waiting"
      : (detail?.status ?? "idle");

  return (
    <div className="chat-page">
      <header className="chat-header">
        {/* 左：收起侧栏（desktop 的 `_sidebar_toggle`） */}
        <IconButton
          icon="sidebar"
          title={sidebarOpen ? "收起侧边栏" : "展开侧边栏"}
          active={!sidebarOpen}
          onClick={toggleSidebar}
        />

        {/* 中：上 = 会话名（点击改名），下 = session id + 状态（desktop 的 title_stack） */}
        <div className="title-stack">
          <button
            type="button"
            className="session-title"
            title="点击修改对话名称"
            onClick={() => void rename()}
          >
            {title}
          </button>
          <div className="session-subtitle">
            {/* 草稿态还没有 id：显示「尚未保存」，别把路由字符串 `new` 当 id */}
            {isDraft ? (
              <span className="status-text">尚未保存 · 发送后创建</span>
            ) : (
              <>
                <span
                  className="session-id"
                  title={sessionId}
                  onClick={copySessionId}
                >
                  {sessionId}
                </span>
                <span className={`status-dot ${statusTone}`} />
                <span className="status-text">{statusText}</span>
              </>
            )}
          </div>
        </div>

        <span className="spacer" />

        {/* 右上角只留 trace。**停止在输入栏**：发送按钮在「正在跑且输入框为空」
            时就地变成「停止」（对齐 desktop 的 `_update_send_button`）——
            两个口子都能取消，用户会不知道点哪个。 */}
        <IconButton
          icon="trace"
          title="观测 · 查看执行 Trace"
          onClick={() => navigate(`/trace?session=${sessionId}`)}
        />
      </header>

      {state.error && (
        <div className="error-bar">
          <span>{state.error}</span>
          <IconButton
            icon="stop"
            title="关闭"
            size={14}
            onClick={() => dispatch({ kind: "clearError" })}
          />
        </div>
      )}

      {state.entries.length === 0 && !state.streaming && (
        <div className="empty-state">
          <img
            className="empty-mark"
            src="/icon-192.png"
            alt=""
            width={72}
            height={72}
          />
          <h1>客观，您来是打尖儿呢，还是住店？</h1>
          <p>
            助手可以调用工具、查记忆、检索知识库。审批过的危险操作会记在「已放行的工具」里。
          </p>
        </div>
      )}

      <MessageList
        entries={state.entries}
        pendingUsers={state.pendingUsers}
        streaming={state.streaming}
        feedback={feedback}
        onRate={rate}
        onMark={mark}
        onFork={(entryId) => void fork(entryId)}
        onRetry={(entryId) => void retry(entryId)}
        onShare={share}
        onCopy={(text) => void doCopy(text)}
        hasPendingApproval={state.pending.length > 0}
      />

      {/* 当前在干什么：**固定**在输入框上方。
          之前只在消息列表里显示，用户往上/往下滚就看不见了（实测抱怨） */}
      <RunStatus memory={state.memory} streaming={state.streaming} />

      <QueueBar items={state.queued} />

      {state.pending.length > 1 && (
        <div className="approval-bulk">
          <span>
            {state.pending.length} 个操作等待审批
          </span>
          <button type="button" disabled={busy} onClick={() => void approveAll()}>
            全部批准
          </button>
          <button
            type="button"
            className="danger"
            disabled={busy}
            onClick={() => void denyAll()}
          >
            全部拒绝
          </button>
        </div>
      )}

      {state.pending.map((pending) => (
        <ApprovalCard
          key={pending.tool_use_id}
          pending={pending}
          busy={busy}
          onApprove={(args, remember) => void approve(pending, args, remember)}
          onDeny={() => void deny(pending)}
        />
      ))}

      <form
        className="composer"
        onSubmit={(event) => {
          event.preventDefault();
          primaryAction();
        }}
      >
        <textarea
          className="composer-input"
          rows={2}
          value={input}
          placeholder={placeholder}
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={(event) => {
            const mode = sendModeOf(event);
            if (mode !== null) {
              event.preventDefault();
              // desktop 的 `_submit_shortcut`：快捷键也会切换下拉里的模式
              setSendMode(mode);
              void send(mode);
            }
          }}
        />

        <div className="composer-toolbar">
          {/* agent / 记忆 / 知识：都是**会话级**配置，改一次整轮生效 */}
          <SessionChips
            detail={detail}
            onChanged={() => void reload()}
            onDraftChange={setDraftConfig}
          />
          <button
            type="button"
            className="composer-chip"
            title="重新加载这个会话"
            onClick={() => void reload()}
          >
            <Icon name="reload" size={15} />
            reload
          </button>

          <span className="spacer" />

          {/* 组合按钮：左 = 主操作（发送/引导/追加/停止），右 = 选模式 */}
          <div className={`send-group ${stopping ? "stopping" : ""}`}>
            <button
              type="submit"
              className="send-main"
              disabled={!stopping && !input.trim()}
              title={stopping ? "停止当前任务" : SEND_MODE_TITLE[sendMode]}
            >
              <Icon name={stopping ? "stop" : "send"} size={15} />
              {stopping ? "停止" : SEND_MODE_LABEL[sendMode]}
            </button>
            <button
              type="button"
              className="send-toggle"
              title="选择发送模式"
              aria-label="选择发送模式"
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((open) => !open)}
            >
              <Icon name="pulldown" size={12} />
            </button>
            {menuOpen && (
              <div className="send-menu" role="menu">
                {(["replace", "steer", "followup"] as SendMode[]).map(
                  (mode) => (
                    <button
                      key={mode}
                      type="button"
                      role="menuitemradio"
                      aria-checked={sendMode === mode}
                      className={sendMode === mode ? "active" : ""}
                      onClick={() => {
                        setSendMode(mode);
                        setMenuOpen(false);
                      }}
                    >
                      {SEND_MODE_MENU[mode]}
                    </button>
                  ),
                )}
              </div>
            )}
          </div>
        </div>
      </form>

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
