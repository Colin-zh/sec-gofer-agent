/** 左下角的用户（租户）切换器。
 *
 * 身份只改 `localStorage["sec.user"]`：REST 走 `X-Sec-User` header、WS 走
 * `?user=` query，两边都从 `currentUser()` 读 —— 所以切换 = 改 localStorage + 刷新。
 *
 * **为什么需要它**：记忆和知识都是按 `scope`（= user_id）隔离的。不切用户就
 * 没法验证「A 的记忆会不会被 B 看到」。
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { api, currentUser, setCurrentUser } from "../api/client";
import type { UserOut } from "../api/types";
import { Icon } from "./Icon";

export function UserSwitcher() {
  const [items, setItems] = useState<UserOut[]>([]);
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  // **点外部 / Esc 自动关闭**：之前只能再点一次按钮才收起，
  // 点旁边任何位置菜单都杵在那儿（实测反馈）。
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent | TouchEvent) => {
      const root = rootRef.current;
      if (root && !root.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("touchstart", onPointerDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("touchstart", onPointerDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  const me = currentUser();

  const reload = useCallback(async () => {
    try {
      setItems((await api.listUsers()).items);
    } catch {
      setItems([]);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const switchTo = useCallback((userId: string) => {
    if (userId === currentUser()) return;
    setCurrentUser(userId);
    // **必须跳回新对话**，不能只 reload：当前 URL 里的 session 属于上一个用户，
    // 换人之后 `GET /sessions/{id}` 会 404（`session not found`）—— 用户切完就
    // 看到一条红色报错。新身份下本来就该从「自己的东西」开始。
    window.location.assign("/chat/new");
  }, []);

  const create = useCallback(() => {
    const name = window.prompt("新用户 id（你自己记住它，没有注册流程）", "");
    const trimmed = (name ?? "").trim();
    if (!trimmed) return;
    switchTo(trimmed);
  }, [switchTo]);

  const remove = useCallback(
    async (userId: string) => {
      if (userId === me) {
        window.alert("不能删除当前用户 —— 先切到别的用户再删。");
        return;
      }
      if (userId === "local") {
        window.alert("local 是内置默认用户，不能删除。");
        return;
      }
      if (!window.confirm(`删除用户「${userId}」和他的全部会话 / 记忆 / 私有知识？`)) return;
      try {
        const r = await api.deleteUser(userId);
        window.alert(
          `已删除：${r.sessions} 个会话 · ${r.memories} 条记忆 · ${r.documents} 个知识块`,
        );
        await reload();
      } catch (exc) {
        window.alert(String(exc));
      }
    },
    [me, reload],
  );

  return (
    <div className="user-switcher" ref={rootRef}>
      <button
        type="button"
        className="foot-link user-current"
        title="切换用户（记忆和知识按用户隔离）"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <Icon name="user" size={18} />
        <span className="user-name">{me}</span>
        <span className="user-caret">▾</span>
      </button>

      {open && (
        <div className="user-menu">
          {items.map((item) => (
            <div key={item.id} className={`user-row ${item.current ? "active" : ""}`}>
              <button type="button" onClick={() => switchTo(item.id)}>
                {item.id}
                {item.current && <span className="menu-hint">当前</span>}
              </button>
              {!item.current && !item.locked && (
                <button
                  type="button"
                  className="user-del"
                  title={`删除 ${item.id}`}
                  onClick={() => void remove(item.id)}
                >
                  ×
                </button>
              )}
            </div>
          ))}
          <button type="button" className="user-new" onClick={create}>
            + 新增用户
          </button>
          <p className="menu-note">
            没有注册流程：输入一个新 id 就切过去，第一次发消息时自动创建。
          </p>
        </div>
      )}
    </div>
  );
}
