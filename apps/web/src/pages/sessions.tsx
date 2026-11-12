/** 侧栏：严格对齐 sec-desktop `window.py::_build_sidebar` 的层级。
 *
 * desktop 的结构（从上到下）：
 *   品牌行（图标 + 名称 + 置顶）
 *   新对话
 *   快捷指令
 *   定时任务
 *   知识·记忆·产物（可展开）→ 知识管理 / 长期记忆
 *   扩展能力（可展开）→ 6 个分类
 *   [最近会话] + 刷新
 *   搜索框
 *   会话列表
 *   工作区路径 + [?] 帮助
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";

import { api } from "../api/client";
import type { SessionSummary } from "../api/types";
import { Icon } from "../components/Icon";
import { IconButton } from "../components/IconButton";
import { statusLabel } from "../ui/labels";
import { useLayout } from "../ui/layout";

/** desktop 的 `TOOL_CATEGORIES`（tool_page.py） */
const TOOL_CATEGORIES: { key: string; title: string }[] = [
  { key: "agent", title: "智能体" },
  { key: "prompt", title: "提示词库" },
  { key: "tool", title: "工具" },
  { key: "skill", title: "技能" },
  { key: "mcp", title: "MCP" },
  { key: "extension", title: "插件" },
];

export function SessionSidebar() {
  // ⚠️ **不能用 `useParams()`**：侧栏渲染在 `<Routes>` **外面**，那里没有路由上下文
  // 的 params，`useParams()` 返回空对象 —— 删除当前会话后「跳走」和列表高亮都不会生效
  // （实测过）。`useMatch` 直接拿整个路径匹配，不受嵌套层级影响。
  const sessionId = useMatch("/chat/:sessionId")?.params.sessionId;
  const { sidebarOpen, sidebarWidth } = useLayout();
  const navigate = useNavigate();
  const [items, setItems] = useState<SessionSummary[]>([]);
  const [query, setQuery] = useState("");
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);

  const reload = useCallback(async () => {
    setItems(await api.listSessions());
  }, []);

  useEffect(() => {
    void reload();
  }, [reload, sessionId]);

  // chat 页在新会话 / fork / 一轮跑完后会广播这个事件
  useEffect(() => {
    const refresh = () => void reload();
    window.addEventListener("sec:sessions-changed", refresh);
    return () => window.removeEventListener("sec:sessions-changed", refresh);
  }, [reload]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return items;
    return items.filter((item) =>
      (item.name || item.display_name).toLowerCase().includes(needle),
    );
  }, [items, query]);

  if (!sidebarOpen) return null;

  return (
    <aside className="sidebar" style={{ width: sidebarWidth }}>
      {/* ── 品牌行 ── */}
      <div className="brand">
        <img
          className="brand-logo"
          src="/icon-192.png"
          alt=""
          width={28}
          height={28}
        />
        <span className="brand-name">Sec · 小二</span>
      </div>

      {/* ── 三个顶层动作 ── */}
      <button
        type="button"
        className="side-action"
        // **点「新对话」不建会话**：只是进入草稿态。真正落库发生在第一次提交时
        // （否则每点一次就在侧栏留一条空记录 —— 用户抱怨过）。
        onClick={() => navigate("/chat/new")}
      >
        <Icon name="new" size={17} />
        新对话
      </button>

      <Link className="side-action" to="/commands">
        <Icon name="instructions" size={17} />
        快捷指令
      </Link>

      <Link className="side-action" to="/tasks">
        <Icon name="timer" size={17} />
        定时任务
      </Link>

      {/* ── 知识·记忆·产物（可展开，对齐 desktop）── */}
      <button
        type="button"
        className={`side-action expandable ${memoryOpen ? "open" : ""}`}
        aria-expanded={memoryOpen}
        onClick={() => setMemoryOpen((open) => !open)}
      >
        <Icon name="memory" size={17} />
        知识·记忆
        <Icon name="more" size={14} className={memoryOpen ? "rotated" : ""} />
      </button>
      {memoryOpen && (
        <div className="side-group">
          <Link to="/knowledge">知识管理</Link>
          <Link to="/memory">长期记忆</Link>
        </div>
      )}

      {/* ── 扩展能力（可展开）── */}
      <button
        type="button"
        className={`side-action expandable ${toolsOpen ? "open" : ""}`}
        aria-expanded={toolsOpen}
        onClick={() => setToolsOpen((open) => !open)}
      >
        <Icon name="components" size={17} />
        扩展能力
        <Icon name="more" size={14} className={toolsOpen ? "rotated" : ""} />
      </button>
      {toolsOpen && (
        <div className="side-group">
          {TOOL_CATEGORIES.map((category) => (
            <Link key={category.key} to={`/tools?kind=${category.key}`}>
              {category.title}
              <span className="group-count">—</span>
            </Link>
          ))}
        </div>
      )}

      {/* ── 最近会话 ── */}
      <div className="section-label">
        <span>最近会话</span>
        <IconButton
          icon="refresh"
          title="刷新最近会话"
          size={14}
          onClick={() => void reload()}
        />
      </div>

      <input
        className="session-search"
        type="search"
        placeholder="搜索会话"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
      />

      {filtered.length === 0 && (
        <div className="sidebar-empty">
          {query ? "没有匹配的会话" : "还没有会话"}
        </div>
      )}
      <ul className="session-list">
        {filtered.map((item) => (
          <li key={item.id} className={item.id === sessionId ? "active" : ""}>
            <Link to={`/chat/${item.id}`}>
              <span className="session-name">{item.display_name}</span>
              <span className="session-meta">
                {statusLabel(item.status)} · {item.message_count} 条
              </span>
            </Link>
            <button
              type="button"
              className="row-action"
              title="重命名"
              onClick={async () => {
                const next = window.prompt("新名字", item.name);
                if (next === null) return;
                await api.renameSession(item.id, next);
                void reload();
              }}
            >
              改名
            </button>
            <button
              type="button"
              className="row-action danger"
              title="删除"
              onClick={async () => {
                if (!window.confirm(`删除「${item.display_name}」？`)) return;
                const detail = await api.getSession(item.id);
                await api.deleteSession(item.id, detail.version);
                if (item.id === sessionId) navigate("/chat/new");
                void reload();
              }}
            >
              删除
            </button>
          </li>
        ))}
      </ul>

      {/* ── 底部：入口（desktop 是工作区路径 + ? 按钮）── */}
      <div className="sidebar-foot">
        <Link to="/rules" className="foot-link">
          <Icon name="pass" size={15} />
          已放行的工具
        </Link>
        <a href="/docs" target="_blank" rel="noreferrer" className="foot-link">
          <Icon name="help" size={15} />
          API 文档
        </a>
      </div>
    </aside>
  );
}
