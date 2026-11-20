/** 能力手册：把 `docs/notes` 的设计文档搬进产品（只读）。
 *
 * 左：目录树（子库 → 二级目录 → 文档，数据来自 `GET /api/manual/tree`）
 * 中：正文（服务端已把 `[[双链]]` 换成 `/manual/<path>` 链接）
 * 右：本页大纲（`##`/`###`）
 *
 * 内容**不在前端打包**：167 篇 md ≈ 2MB，按需从 server 拉；改文档刷新即见。
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link, useParams } from "react-router-dom";

import { api } from "../api/client";
import { BackToChatButton } from "../components/BackToChatButton";
import { Icon } from "../components/Icon";
import { IconButton } from "../components/IconButton";

type DocMeta = {
  path: string;
  title: string;
  tags: string[];
  status: string;
  module: string;
};
type Section = { key: string; label: string; docs: DocMeta[] };
type Group = { key: string; label: string; sections: Section[] };
type ManualPageBody = {
  path: string;
  title: string;
  tags: string[];
  status: string;
  module: string;
  markdown: string;
  outline: { level: number; text: string }[];
};
type SearchItem = { path: string; title: string; status: string; snippet: string };

export function ManualPage() {
  const params = useParams();
  const path = (params["*"] ?? "").trim();

  const [groups, setGroups] = useState<Group[]>([]);
  const [page, setPage] = useState<ManualPageBody | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchItem[]>([]);
  const [openSections, setOpenSections] = useState<Set<string>>(new Set());

  const loadTree = useCallback(async () => {
    try {
      const body = await api.manualTree();
      setGroups(body.groups);
      setError(null);
    } catch (exc) {
      setError(String(exc));
    }
  }, []);

  /** **刷新同步**：重扫目录 + 重读当前篇。
   *
   * 目录树只在进页面时拉一次 —— 在别处新增/删除了 md 文件，或者容器里挂了
   * `docs/notes`、文档刚改过，点这个按钮就立刻对上（server 端按目录签名失效缓存）。 */
  const [syncing, setSyncing] = useState(false);
  const sync = useCallback(async () => {
    setSyncing(true);
    try {
      await loadTree();
      if (path) setPage(await api.manualPage(path));
    } catch (exc) {
      setError(String(exc));
    } finally {
      setSyncing(false);
    }
  }, [loadTree, path]);

  useEffect(() => {
    void loadTree();
  }, [loadTree]);

  useEffect(() => {
    if (!path) {
      setPage(null);
      return;
    }
    void api
      .manualPage(path)
      .then(setPage)
      .catch((exc) => setError(String(exc)));
  }, [path]);

  // 搜索（debounce 200ms）
  useEffect(() => {
    const needle = query.trim();
    if (!needle) {
      setResults([]);
      return;
    }
    const timer = window.setTimeout(() => {
      void api
        .manualSearch(needle)
        .then((body) => setResults(body.items))
        .catch((exc) => setError(String(exc)));
    }, 200);
    return () => window.clearTimeout(timer);
  }, [query]);

  const toggleSection = useCallback((key: string) => {
    setOpenSections((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);

  // 当前文档所在的二级目录默认展开
  const activeSection = useMemo(() => {
    if (!path) return "";
    const parts = path.split("/");
    return `${parts[0]}/${parts[1] ?? ""}`;
  }, [path]);

  const isOpen = (group: string, section: string) =>
    openSections.has(`${group}/${section}`) || activeSection === `${group}/${section}`;

  return (
    <div className="manual-page">
      <header className="manual-head">
        <span className="manual-icon">
          <Icon name="manual" size={20} />
        </span>
        <div>
          <h1>能力手册</h1>
          <p>
            来自 <code>docs/notes</code> 的设计文档 · 只读
          </p>
        </div>
        <span className="spacer" />
        <input
          className="manual-search"
          type="search"
          placeholder="搜索文档（标题 / 正文）"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <IconButton
          icon="reload"
          title={syncing ? "正在同步…" : "刷新同步（重扫 docs/notes）"}
          size={16}
          disabled={syncing}
          className={syncing ? "syncing" : ""}
          onClick={() => void sync()}
        />
        <BackToChatButton />
      </header>

      {error && <p className="panel-error">{error}</p>}

      <div className="manual-cols">
        <aside className="manual-side">
          {results.length > 0 ? (
            <ul className="manual-results">
              {results.map((item) => (
                <li key={item.path}>
                  <Link to={`/manual/${item.path}`} onClick={() => setQuery("")}>
                    <strong>{item.title}</strong>
                    {item.snippet && <span>{item.snippet}</span>}
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            groups.map((group) => (
              <div key={group.key} className="manual-group">
                <div className="manual-group-label">{group.label}</div>
                {group.sections.map((section) => (
                  <div key={section.key}>
                    <button
                      type="button"
                      className="manual-section"
                      onClick={() => toggleSection(`${group.key}/${section.key}`)}
                    >
                      <span className={`caret-glyph ${isOpen(group.key, section.key) ? "open" : ""}`} />
                      {section.label}
                      <span className="manual-count">{section.docs.length}</span>
                    </button>
                    {isOpen(group.key, section.key) && (
                      <ul className="manual-docs">
                        {section.docs.map((doc) => (
                          <li key={doc.path}>
                            <Link
                              to={`/manual/${doc.path}`}
                              className={doc.path === path ? "active" : ""}
                              title={doc.path}
                            >
                              {doc.title}
                              {doc.status.startsWith("planned") && (
                                <span className="manual-badge">规划</span>
                              )}
                            </Link>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                ))}
              </div>
            ))
          )}
        </aside>

        <article className="manual-body">
          {page ? (
            <>
              <h1 className="manual-title">{page.title}</h1>
              <div className="manual-meta">
                {page.status && <span className="tag">{page.status}</span>}
                {page.tags.map((tag) => (
                  <span className="tag ok" key={tag}>
                    {tag}
                  </span>
                ))}
                {page.module && <code className="manual-module">{page.module}</code>}
              </div>
              <div className="markdown">
                <ReactMarkdown
                  remarkPlugins={[remarkGfm]}
                  components={{
                    // 内部文档链接走 SPA 路由，避免整页刷新
                    a: ({ href, children }) =>
                      href && href.startsWith("/manual/") ? (
                        <Link to={href}>{children}</Link>
                      ) : (
                        <a href={href} target="_blank" rel="noreferrer">
                          {children}
                        </a>
                      ),
                  }}
                >
                  {page.markdown}
                </ReactMarkdown>
              </div>
            </>
          ) : (
            <p className="panel-hint">
              左侧选一篇开始读。评估域建议从 <code>指标体系速查</code> 进。
            </p>
          )}
        </article>

        <aside className="manual-outline">
          {page && page.outline.length > 0 && (
            <>
              <div className="manual-group-label">本页大纲</div>
              <ul>
                {page.outline.map((item, index) => (
                  <li key={`${item.text}-${index}`} className={`lv${item.level}`}>
                    {item.text}
                  </li>
                ))}
              </ul>
            </>
          )}
        </aside>
      </div>
    </div>
  );
}
