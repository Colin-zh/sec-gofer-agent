/** 对话记录：严格对齐 sec-desktop 的 `conversation.py`。
 *
 * desktop 的三条视觉规则：
 *   ① 用户消息是 `#e9edf3` 气泡（圆角 14px），**右对齐**
 *   ② 助手消息**没有气泡**——透明背景、铺满宽度、正文用 Markdown
 *   ③ 思考 / 工具调用收进可折叠的「处理过程」组，默认折叠
 *
 * 助手消息的操作栏（复制 / 标记 / 赞 / 踩 / 分支 / 重试 / 分享）**在生成完成后**
 * 才出现，右侧顺带显示耗时与时间戳——和 desktop 的 `set_end_time()` 一致。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import type { MessageOut, ProcessStep, Rating } from "../api/types";
import type { StreamBuffer } from "../ws/reducer";
import { Icon } from "./Icon";

interface Props {
  entries: MessageOut[];
  /** 刚提交、还没被服务端确认的用户消息（可能多条：steer / followup 可追加） */
  pendingUsers: MessageOut[];
  streaming: StreamBuffer | null;
  feedback: Record<string, { rating: Rating | ""; marked: boolean }>;
  onRate: (entryId: string, rating: Rating) => void;
  onMark: (entryId: string) => void;
  onFork: (entryId: string) => void;
  onRetry: (entryId: string) => void;
  onShare: (entry: MessageOut) => void;
  onCopy: (text: string) => void;
}

export function MessageList({
  entries,
  pendingUsers,
  streaming,
  feedback,
  onRate,
  onMark,
  onFork,
  onRetry,
  onShare,
  onCopy,
}: Props) {
  const visible = useMemo(
    () => (pendingUsers.length > 0 ? [...entries, ...pendingUsers] : entries),
    [entries, pendingUsers],
  );
  const pendingIds = useMemo(
    () => new Set(pendingUsers.map((message) => message.id)),
    [pendingUsers],
  );

  const scroller = useRef<HTMLDivElement | null>(null);
  const anchors = useRef<Map<string, HTMLElement>>(new Map());
  const [activeAnchor, setActiveAnchor] = useState<string | null>(null);
  const [atBottom, setAtBottom] = useState(true);

  // 用户消息 = 导航锚点（desktop 的 `_add_user_marker`）
  const userIndex = useMemo(() => {
    const map = new Map<string, number>();
    for (const entry of visible) {
      if (entry.role === "user") map.set(entry.id, map.size + 1);
    }
    return map;
  }, [visible]);

  const userIds = useMemo(() => [...userIndex.keys()], [userIndex]);

  /** **被标记过的 user 锚点**：某条 assistant 打了「标记」→ 它前面最近的那条
   *  用户输入变绿 `●`（desktop 的 `set_bubble_marked` 就是这么联动的）。 */
  const markedUsers = useMemo(() => {
    const marked = new Set<string>();
    let lastUser: string | null = null;
    for (const entry of visible) {
      if (entry.role === "user") {
        lastUser = entry.id;
      } else if (lastUser !== null && feedback[entry.id]?.marked) {
        marked.add(lastUser);
      }
    }
    return marked;
  }, [visible, feedback]);

  const scrollTo = useCallback((id: string) => {
    const node = anchors.current.get(id);
    if (!node) return;
    // 居中而不贴顶：贴顶会让人分不清「这条」和「下一条」的边界
    node.scrollIntoView({ behavior: "smooth", block: "center" });
    setActiveAnchor(id);
  }, []);

  /** `behavior="auto"` 用于「跟随」：`smooth` 会持续触发 `onScroll`，
   * 让 `atBottom` 在中途变成 false，滚动就停在半路（实测）。 */
  const scrollToLatest = useCallback((behavior: ScrollBehavior = "smooth") => {
    const node = scroller.current;
    if (node) node.scrollTo({ top: node.scrollHeight, behavior });
  }, []);

  const onScroll = useCallback(() => {
    const node = scroller.current;
    if (!node) return;
    const away = node.scrollHeight - node.scrollTop - node.clientHeight;
    setAtBottom(away < 120);
    // 视口顶部附近的那条 user 消息 = 当前高亮锚点
    let current: string | null = null;
    for (const id of userIds) {
      const element = anchors.current.get(id);
      if (element && element.getBoundingClientRect().top <= 120) current = id;
    }
    setActiveAnchor(current);
  }, [userIds]);

  // 流式时保持在底部（用户手动上翻后就不打扰）
  useEffect(() => {
    if (atBottom) scrollToLatest("auto");
  }, [visible.length, streaming?.text, atBottom, scrollToLatest]);

  // 首次渲染后也滚一次 + 初始化高亮锚点
  useEffect(() => {
    scrollToLatest("auto");
    onScroll();
  }, [onScroll, scrollToLatest]);

  return (
    <div className="transcript-wrap">
      <div className="transcript" ref={scroller} onScroll={onScroll}>
        {visible.map((entry) => (
          <MessageRow
            key={entry.id}
            entry={entry}
            pending={pendingIds.has(entry.id)}
            feedback={feedback[entry.id]}
            onRate={onRate}
            onMark={onMark}
            onFork={onFork}
            onRetry={onRetry}
            onShare={onShare}
            onCopy={onCopy}
            isLast={entry === visible[visible.length - 1]}
            registerNode={(node) => {
              if (node) anchors.current.set(entry.id, node);
              else anchors.current.delete(entry.id);
            }}
          />
        ))}

        {streaming && <StreamingRow buffer={streaming} />}
      </div>

      {/* 左侧竖排锚点：点一下跳到那条用户输入（desktop 的 `_navigation` 也贴左边） */}
      {userIds.length > 1 && (
        <div className="jump-rail" aria-label="用户输入定位">
          {userIds.map((id) => (
            <button
              key={id}
              type="button"
              className={`jump-dot ${activeAnchor === id ? "active" : ""} ${
                markedUsers.has(id) ? "marked" : ""
              }`}
              title={`跳到第 ${userIndex.get(id)} 条输入${
                markedUsers.has(id) ? "（已标记）" : ""
              }`}
              aria-label={`跳到第 ${userIndex.get(id)} 条输入`}
              onClick={() => scrollTo(id)}
            >
              {markedUsers.has(id) ? "●" : "—"}
            </button>
          ))}
        </div>
      )}

      {/* 离开底部时出现：回到最近对话 */}
      {!atBottom && (
        <button
          type="button"
          className="jump-latest"
          onClick={() => scrollToLatest("smooth")}
        >
          ↓ 回到最新
        </button>
      )}
    </div>
  );
}

// ── 一条消息 ────────────────────────────────────────────

function MessageRow({
  entry,
  pending,
  feedback,
  onRate,
  onMark,
  onFork,
  onRetry,
  onShare,
  onCopy,
  isLast,
  registerNode,
}: {
  entry: MessageOut;
  pending: boolean;
  feedback?: { rating: Rating | ""; marked: boolean };
  onRate: (entryId: string, rating: Rating) => void;
  onMark: (entryId: string) => void;
  onFork: (entryId: string) => void;
  onRetry: (entryId: string) => void;
  onShare: (entry: MessageOut) => void;
  onCopy: (text: string) => void;
  isLast: boolean;
  registerNode: (node: HTMLElement | null) => void;
}) {
  const isUser = entry.role === "user";
  const process = entry.process ?? [];
  // 只有「DB 里真实存在」的消息才能点赞/标记/重试：
  // `local-*` 是乐观追加的用户消息，`stream-*` 是还没对账的流式结果。
  const actionable =
    !pending &&
    !entry.id.startsWith("local-") &&
    !entry.id.startsWith("stream-");

  if (isUser) {
    return (
      <div className="row row-user" ref={registerNode}>
        <div className="bubble-col">
          {/* 日期时间在气泡**上方**：往下滚的时候先看到「什么时候说的」 */}
          <time
            className="bubble-time"
            dateTime={new Date(entry.timestamp * 1000).toISOString()}
            title={new Date(entry.timestamp * 1000).toLocaleString()}
          >
            {formatWhen(entry.timestamp)}
          </time>
          <div className={`bubble-user ${pending ? "pending" : ""}`}>
            {entry.text}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="row row-agent" ref={registerNode}>
      <div className="agent-body">
        {process.length > 0 && <ProcessGroup steps={process} live={false} />}
        {entry.text.trim() !== "" && (
          <div className="markdown">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {entry.text}
            </ReactMarkdown>
          </div>
        )}
        {entry.text.trim() !== "" && (
          <div className="agent-actions">
            <ActionButton
              icon="copy"
              title="复制正文"
              onClick={() => onCopy(entry.text)}
            />
            <ActionButton
              icon={feedback?.marked ? "mark-active" : "mark"}
              title={feedback?.marked ? "取消标记" : "标记"}
              active={feedback?.marked}
              disabled={!actionable}
              onClick={() => actionable && onMark(entry.id)}
            />
            <ActionButton
              icon={feedback?.rating === "up" ? "like-active" : "like"}
              title={feedback?.rating === "up" ? "取消点赞" : "点赞"}
              active={feedback?.rating === "up"}
              disabled={!actionable}
              onClick={() => actionable && onRate(entry.id, "up")}
            />
            <ActionButton
              icon={feedback?.rating === "down" ? "dislike-active" : "dislike"}
              title={feedback?.rating === "down" ? "取消点踩" : "点踩"}
              active={feedback?.rating === "down"}
              disabled={!actionable}
              onClick={() => actionable && onRate(entry.id, "down")}
            />
            <ActionButton
              icon="fork"
              title="从这里分支"
              disabled={!actionable}
              onClick={() => actionable && onFork(entry.id)}
            />
            <ActionButton
              icon="retry"
              title={
                isLast
                  ? "重新生成"
                  : "从这里重新生成（会丢弃这条之后的对话，旧版本仍在树里）"
              }
              disabled={!actionable}
              onClick={() => actionable && onRetry(entry.id)}
            />
            <ActionButton
              icon="share"
              title="导出这段对话为 Markdown 文件"
              onClick={() => onShare(entry)}
            />
            {/* 耗时 / 时间在**所有图标之后**，整组靠左（不推到最右） */}
            <span className="actions-divider" />
            <span className="agent-footnote">
              <time title={new Date(entry.timestamp * 1000).toLocaleString()}>
                {new Date(entry.timestamp * 1000).toLocaleTimeString()}
              </time>
              {entry.duration_ms
                ? ` · 耗时 ${formatDuration(entry.duration_ms)}`
                : ""}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

// ── 流式中的那条 ────────────────────────────────────────

function StreamingRow({ buffer }: { buffer: StreamBuffer }) {
  const steps: ProcessStep[] = buffer.reasoning.trim()
    ? [
        ...buffer.steps,
        {
          kind: "reasoning" as const,
          label: buffer.reasoning,
          detail: "",
          tool_use_id: null,
          is_error: false,
        },
      ]
    : buffer.steps;

  return (
    <div className="row row-agent">
      <div className="agent-body">
        {steps.length > 0 && <ProcessGroup steps={steps} live />}
        {buffer.text ? (
          <div className="markdown">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {buffer.text}
            </ReactMarkdown>
            <span className="caret" />
          </div>
        ) : (
          steps.length === 0 && (
            <div className="thinking">
              <span className="dot" />
              <span className="dot" />
              <span className="dot" />
            </div>
          )
        )}
      </div>
    </div>
  );
}

// ── 处理过程（可折叠）────────────────────────────────────

function ProcessGroup({
  steps,
  live,
}: {
  steps: ProcessStep[];
  live?: boolean;
}) {
  const [open, setOpen] = useState(false);
  // 耗时只放在底部（`agent-footnote`）：同一个数字出现在两处会让人以为是两件事。
  const toolCount = steps.filter((step) => step.kind === "tool").length;

  return (
    <div className="process">
      <button
        type="button"
        className="process-toggle"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span className={`caret-glyph ${open ? "open" : ""}`}>▸</span>
        处理过程 · {steps.length} 条记录
        {toolCount > 0 ? `（${toolCount} 次工具调用）` : ""}
        {live && <span className="live-hint">进行中</span>}
      </button>
      {open && (
        <ol className="process-steps">
          {steps.map((step, index) => (
            <li
              key={`${step.kind}-${index}`}
              className={step.kind === "tool" ? "step-tool" : ""}
            >
              {step.kind === "tool" ? (
                <>
                  <code>{step.label}</code>
                  {step.detail && (
                    <span className="step-detail">{step.detail}</span>
                  )}
                  {step.is_error && <span className="step-error">失败</span>}
                </>
              ) : (
                <span className="step-thought">{step.label}</span>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

// ── 小组件 ──────────────────────────────────────────────

function ActionButton({
  icon,
  title,
  active,
  disabled,
  onClick,
}: {
  icon: string;
  title: string;
  active?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  const click = useCallback(() => {
    if (!disabled) onClick();
  }, [disabled, onClick]);
  return (
    <button
      type="button"
      className={`action-btn ${active ? "active" : ""}`}
      title={title}
      aria-label={title}
      aria-pressed={active}
      disabled={disabled}
      onClick={click}
    >
      <Icon name={icon} size={15} />
    </button>
  );
}

/**
 * 用户消息上方的日期时间。
 *
 * | 情况 | 显示 |
 * | --- | --- |
 * | 今天 | `今天 11:17` |
 * | 昨天 | `昨天 11:17` |
 * | 今年 | `11-12 11:17` |
 * | 更早 | `2025-11-12 11:17` |
 *
 * **为什么要「今天/昨天」**：绝对日期在小屏幕上占宽度，而「三天内的对话」
 * 是绝大多数使用场景——`今天 11:17` 一秒就能读懂，`2026-11-12 11:17` 要数位数。
 */
export function formatWhen(timestamp: number): string {
  const date = new Date(timestamp * 1000);
  const now = new Date();
  const pad = (value: number) => String(value).padStart(2, "0");
  const clock = `${pad(date.getHours())}:${pad(date.getMinutes())}`;

  const startOfToday = new Date(
    now.getFullYear(),
    now.getMonth(),
    now.getDate(),
  ).getTime();
  const startOfDate = new Date(
    date.getFullYear(),
    date.getMonth(),
    date.getDate(),
  ).getTime();
  const days = Math.round((startOfToday - startOfDate) / 86_400_000);

  if (days === 0) return `今天 ${clock}`;
  if (days === 1) return `昨天 ${clock}`;
  const monthDay = `${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  if (days < 365 && date.getFullYear() === now.getFullYear())
    return `${monthDay} ${clock}`;
  return `${date.getFullYear()}-${monthDay} ${clock}`;
}

export function formatDuration(ms: number): string {
  const seconds = Math.max(1, Math.round(ms / 1000));
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return `${minutes} 分 ${rest} 秒`;
}
