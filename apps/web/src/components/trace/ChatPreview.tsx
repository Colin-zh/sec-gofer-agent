/** 把 LLM 的 `input` 文本渲染成**对话消息**（对齐 Langfuse 的 Preview）。
 *
 * 数据来源是 SDK 的 `_io_text()`，格式固定：
 *
 *     [system]
 *     你是乐于助人的助手…
 *
 *     [user]
 *     用 ls 看下当前目录
 *
 *     [assistant]
 *     …
 *
 * 所以按 `[role]` 行切开就行 —— 不用猜结构。
 */

import { useState } from "react";

export interface ChatTurn {
  role: string;
  body: string;
}

/** `[role]\n正文` 序列 → 消息列表。解析不出来就当成一条 `text`。 */
export function parseIoText(text: string): ChatTurn[] {
  const lines = text.split("\n");
  const turns: ChatTurn[] = [];
  let role: string | null = null;
  let buffer: string[] = [];
  const flush = () => {
    if (role !== null || buffer.length > 0) {
      turns.push({ role: role ?? "", body: buffer.join("\n").trim() });
    }
    buffer = [];
  };
  for (const line of lines) {
    const match = /^\[([a-z_]+)\]$/.exec(line.trim());
    if (match) {
      flush();
      role = match[1] ?? "";
    } else {
      buffer.push(line);
    }
  }
  flush();
  return turns.filter((turn) => turn.role || turn.body);
}

const ROLE_LABEL: Record<string, string> = {
  system: "System",
  user: "User",
  assistant: "Assistant",
  tool: "Tool",
  tool_result: "Tool Result",
};

/** 渲染一段 `[role]` 序列。`collapseAfter` 之外的折叠成一行。 */
export function ChatPreview({ text }: { text: string }) {
  const turns = parseIoText(text);
  // 只有一条且没有角色（纯文本回复）→ 直接给气泡，不做角色标签
  if (turns.length === 1 && !turns[0]?.role) {
    return <MessageBubble role="" body={turns[0]?.body ?? ""} />;
  }
  return (
    <div className="chat-preview">
      {turns.map((turn, index) => (
        <CollapsibleMessage
          key={`${turn.role}-${index}`}
          index={index}
          turn={turn}
        />
      ))}
    </div>
  );
}

/** 前面的历史默认折叠（Langfuse 的「N other messages」），最后两条展开。 */
function CollapsibleMessage({ index, turn }: { index: number; turn: ChatTurn }) {
  const [open, setOpen] = useState(index >= 0);
  if (!open) {
    return (
      <button
        type="button"
        className="chat-fold"
        onClick={() => setOpen(true)}
      >
        ▸ {ROLE_LABEL[turn.role] ?? turn.role}（{turn.body.length} 字）
      </button>
    );
  }
  return (
    <div className="chat-turn">
      <div className="chat-role">
        <span>{ROLE_LABEL[turn.role] ?? (turn.role || "Message")}</span>
        <button
          type="button"
          className="chat-fold-btn"
          title="收起"
          onClick={() => setOpen(false)}
        >
          ▾
        </button>
      </div>
      <MessageBubble role={turn.role} body={turn.body} />
    </div>
  );
}

/** 一条消息：气泡 + 代码块识别（```lang）。 */
function MessageBubble({ role, body }: { role: string; body: string }) {
  const segments = splitCodeFences(body);
  return (
    <div className={`chat-bubble ${role === "system" ? "system" : ""}`}>
      {segments.map((segment, index) =>
        segment.lang !== undefined ? (
          <CodeBlock key={index} lang={segment.lang} code={segment.text} />
        ) : (
          <p key={index} className="chat-text">
            {segment.text}
          </p>
        ),
      )}
      {body.trim() === "" && <p className="chat-text muted">（空）</p>}
    </div>
  );
}

interface Segment {
  lang?: string;
  text: string;
}

/** 按 ``` 切分，围栏内的当代码块。 */
function splitCodeFences(body: string): Segment[] {
  const out: Segment[] = [];
  const parts = body.split(/```/);
  parts.forEach((part, index) => {
    // 奇数下标 = 围栏内
    if (index % 2 === 1) {
      const newline = part.indexOf("\n");
      const lang = newline >= 0 ? part.slice(0, newline).trim() : "";
      out.push({ lang: lang || "text", text: part.slice(newline + 1) });
    } else if (part.trim()) {
      out.push({ text: part.trim() });
    }
  });
  return out;
}

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  return (
    <div className="chat-code">
      <div className="chat-code-head">
        <span>{lang}</span>
        <button
          type="button"
          className="chat-copy"
          title="复制代码"
          onClick={() => void navigator.clipboard.writeText(code)}
        >
          复制
        </button>
      </div>
      <pre>{code}</pre>
    </div>
  );
}
