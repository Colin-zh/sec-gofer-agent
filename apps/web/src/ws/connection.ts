/** 单例 WS：按 session 建连，指数退避重连。
 *
 * 契约见 `docs/notes/SecGoferWeb/chat.md`：
 * **不做事件回放** —— 重连后靠 REST 拉历史，WS 只收后续增量。
 */

import { currentUser } from "../api/client";
import type { ClientFrame, ServerFrame } from "../api/types";

const MAX_BACKOFF_MS = 30_000;

export interface WsHandlers {
  onFrame: (frame: ServerFrame) => void;
  onOpen?: () => void;
  onClose?: () => void;
}

export class SessionSocket {
  private socket: WebSocket | null = null;
  private attempt = 0;
  private closedByUser = false;
  private timer: number | null = null;

  constructor(
    private readonly sessionId: string,
    private readonly handlers: WsHandlers,
  ) {}

  get url(): string {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    // 浏览器 WS 不能设 header → 身份走 query（见 server 的 `ws_endpoint`）
    const params = new URLSearchParams({
      session_id: this.sessionId,
      user: currentUser(),
    });
    return `${protocol}//${location.host}/ws?${params.toString()}`;
  }

  connect(): void {
    this.closedByUser = false;
    const socket = new WebSocket(this.url);
    this.socket = socket;

    socket.onopen = () => {
      this.attempt = 0;
      this.handlers.onOpen?.();
    };

    socket.onmessage = (event: MessageEvent<string>) => {
      const frame = safeParse(event.data);
      if (frame) this.handlers.onFrame(frame);
    };

    socket.onclose = () => {
      this.handlers.onClose?.();
      if (!this.closedByUser) this.scheduleReconnect();
    };

    socket.onerror = () => socket.close();
  }

  send(frame: ClientFrame): void {
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify(frame));
    }
  }

  close(): void {
    this.closedByUser = true;
    if (this.timer !== null) {
      window.clearTimeout(this.timer);
      this.timer = null;
    }
    this.socket?.close();
    this.socket = null;
  }

  private scheduleReconnect(): void {
    const delay = Math.min(MAX_BACKOFF_MS, 1000 * 2 ** this.attempt);
    this.attempt += 1;
    this.timer = window.setTimeout(() => this.connect(), delay);
  }
}

function safeParse(raw: string): ServerFrame | null {
  try {
    return JSON.parse(raw) as ServerFrame;
  } catch {
    return null;
  }
}
