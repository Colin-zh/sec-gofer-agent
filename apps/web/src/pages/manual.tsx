/** 能力手册：把 `docs/notes` 的设计文档搬进产品（只读）。
 *
 * 左：目录树（子库 → 二级目录 → 文档，数据来自 `GET /api/manual/tree`）
 * 中：正文（服务端已把 `[[双链]]` 换成 `/manual/<path>` 链接）
 * 右：本页大纲（`##`/`###`）
 *
 * 内容**不在前端打包**：167 篇 md ≈ 2MB，按需从 server 拉；改文档刷新即见。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api } from "../api/client";
import { BackToChatButton } from "../components/BackToChatButton";
import { Icon } from "../components/Icon";
import { IconButton } from "../components/IconButton";
import { Markdown } from "../components/Markdown";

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
  /** 文件名（带 `.md`）—— 顶部那行显示「这是哪个文件」，正文 H1 才是文档标题 */
  filename: string;
  title: string;
  tags: string[];
  status: string;
  module: string;
  markdown: string;
  outline: { level: number; text: string }[];
};
type SearchItem = { path: string; title: string; status: string; snippet: string };

/** 标题 → 稳定的锚点 id。中文原样保留（HTML5 允许），空白与标点折成 `-`。
 *
 *  服务端的大纲只给 `{level, text}`（不自造 id），id 由**渲染后的真实标题**生成 ——
 *  这样文档里写 `## 一、分层架构` 还是 `## 一、 分层架构` 都能对上，也不会因为
 *  代码块里有 `## xxx` 而错位。
 */
function slugify(text: string): string {
  const slug = text
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}_]+/gu, "-")
    .replace(/^-+|-+$/g, "");
  return slug || "section";
}

export function ManualPage() {
  const params = useParams();
  const path = (params["*"] ?? "").trim();

  const [groups, setGroups] = useState<Group[]>([]);
  const [page, setPage] = useState<ManualPageBody | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchItem[]>([]);
  /** 目录折叠状态：**只存用户手动点过的**（key → 要不要展开）。
   *
   *  之前是「`openSections` 集合 或 当前文档所在目录 ⇒ 展开」，那个 `或` 让当前
   *  文档所在的目录**永远收不起来**（点了只是把 key 从集合里删掉，另一半仍然成立）。
   *  现在改成三态：没点过 ⇒ 看它是不是当前文档所在的目录；点过 ⇒ 听用户的。 */
  const [overrides, setOverrides] = useState<Map<string, boolean>>(new Map());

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

  const toggleSection = useCallback((key: string, open: boolean) => {
    setOverrides((prev) => new Map(prev).set(key, !open));
  }, []);

  // 当前文档所在的二级目录默认展开
  const activeSection = useMemo(() => {
    if (!path) return "";
    const parts = path.split("/");
    return `${parts[0]}/${parts[1] ?? ""}`;
  }, [path]);

  const isOpen = (group: string, section: string) => {
    const key = `${group}/${section}`;
    return overrides.get(key) ?? activeSection === key;
  };

  // 换了文档就把新位置那一条覆盖删掉，让它按「当前文档所在目录」重新展开。
  // （否则你折叠过某目录后，之后再跳到这个目录里的别的文档，会看不到自己选中的那条）
  useEffect(() => {
    if (!activeSection) return;
    setOverrides((prev) => {
      if (!prev.has(activeSection)) return prev;
      const next = new Map(prev);
      next.delete(activeSection);
      return next;
    });
  }, [activeSection]);

  /** 大纲可点击跳转：
   *
   *  1. 正文渲染完，给每个 `##`/`###` 挂上 id（按真实文本生成，重名追加 `-2`）
   *  2. 大纲项按「同一文本的第几次出现」索引到对应 id
   *  3. 滚动时高亮当前节（`activeHeading`），点完也会立刻标上
   */
  const bodyRef = useRef<HTMLElement | null>(null);
  const headingIds = useRef<Map<string, string[]>>(new Map());
  /** 程序化滚动的保护窗口：这期间不做滚动高亮，否则文末那种「滚不到顶部」的标题
   *  会被立刻改判成别的节，看起来像没点中。 */
  const jumpLock = useRef(0);
  const [activeHeading, setActiveHeading] = useState("");

  const outlineItems = useMemo(() => {
    const seen = new Map<string, number>();
    return (page?.outline ?? []).map((item) => {
      const occurrence = seen.get(item.text) ?? 0;
      seen.set(item.text, occurrence + 1);
      return { ...item, occurrence, id: slugify(item.text) };
    });
  }, [page?.outline]);

  useEffect(() => {
    const root = bodyRef.current;
    if (!root) return;
    const index = new Map<string, string[]>();
    const seen = new Map<string, number>();
    const headings = root.querySelectorAll<HTMLElement>(
      ".markdown h2, .markdown h3",
    );
    for (const element of headings) {
      const text = (element.textContent ?? "").trim();
      const base = slugify(text);
      const count = (seen.get(base) ?? 0) + 1;
      seen.set(base, count);
      const id = count === 1 ? base : `${base}-${count}`;
      element.id = id;
      index.set(text, [...(index.get(text) ?? []), id]);
    }
    headingIds.current = index;
    setActiveHeading("");

    // 从双链带过来的锚点（`[[文档#小节]]`）：id 刚生成，这里补一次定位
    const hash = decodeURIComponent(window.location.hash.replace(/^#/, ""));
    if (hash) {
      document.getElementById(hash)?.scrollIntoView({ block: "start" });
    }
  }, [page?.markdown]);

  // 滚动高亮：正文里最后一个越过顶部的标题就是「当前节」
  useEffect(() => {
    const root = bodyRef.current;
    if (!root) return;
    const sync = () => {
      if (Date.now() < jumpLock.current) return;
      const headings = root.querySelectorAll<HTMLElement>(
        ".markdown h2, .markdown h3",
      );
      if (headings.length === 0) return;
      // 到底了就直接认最后一节：文末那节本来就顶不到最上面（后面没有内容可滚），
      // 按位置判断会把高亮算到前一节去，看起来像没点中。
      const last = headings[headings.length - 1];
      if (last && root.scrollTop + root.clientHeight >= root.scrollHeight - 4) {
        setActiveHeading(last.id);
        return;
      }
      const bar = root.getBoundingClientRect().top + 28;
      let current = "";
      for (const element of headings) {
        if (element.getBoundingClientRect().top <= bar) current = element.id;
      }
      setActiveHeading(current);
    };
    const unlock = () => {
      jumpLock.current = 0;
    };
    sync();
    root.addEventListener("scroll", sync, { passive: true });
    // 自己动手滚了 → 立刻恢复滚动高亮（别等锁过期）
    root.addEventListener("wheel", unlock, { passive: true });
    root.addEventListener("touchstart", unlock, { passive: true });
    return () => {
      root.removeEventListener("scroll", sync);
      root.removeEventListener("wheel", unlock);
      root.removeEventListener("touchstart", unlock);
    };
  }, [page?.markdown]);

  const jumpTo = useCallback((text: string, occurrence: number) => {
    const ids = headingIds.current.get(text.trim()) ?? [];
    const id = ids[occurrence] ?? slugify(text);
    const target = document.getElementById(id);
    if (!target) return;
    // 长文档平滑滚动要一两秒，这期间别让滚动高亮把高亮改判
    jumpLock.current = Date.now() + 1500;
    target.scrollIntoView({ behavior: "smooth", block: "start" });
    setActiveHeading(id);

    // 跳转途中正文还会变高（mermaid 图是异步渲染的）→ 平滑滚动会「少滚一截」，
    // 落点和点击的标题对不上。锁定期内盯住正文尺寸，把目标重新钉回顶部；
    // 用户自己一动滚轮/触摸就解锁（见滚动高亮的 unlock），不再纠正。
    const pin = () => {
      if (Date.now() > jumpLock.current) return;
      const bar = bodyRef.current?.getBoundingClientRect().top ?? 0;
      if (Math.abs(target.getBoundingClientRect().top - bar) > 4) {
        target.scrollIntoView({ block: "start" });
        setActiveHeading(id);
      }
    };
    const content = bodyRef.current?.querySelector(".markdown");
    const observer = content ? new ResizeObserver(pin) : null;
    if (content) observer?.observe(content);
    window.setTimeout(pin, 900);
    window.setTimeout(() => observer?.disconnect(), 1600);
  }, []);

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
                      onClick={() =>
                        toggleSection(
                          `${group.key}/${section.key}`,
                          isOpen(group.key, section.key),
                        )
                      }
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

        <article className="manual-body" ref={bodyRef}>
          {page ? (
            <>
              <div className="manual-title" title={page.path}>
                {page.filename}
              </div>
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
                {/* mermaid：文档里的 ```mermaid 画成 SVG；内部双链走 SPA 路由 */}
                <Markdown mermaid internalPrefix="/manual">
                  {page.markdown}
                </Markdown>
              </div>
            </>
          ) : (
            <p className="panel-hint">
              左侧选一篇开始读。评估域建议从 <code>指标体系速查</code> 进。
            </p>
          )}
        </article>

        <aside className="manual-outline">
          {outlineItems.length > 0 && (
            <>
              <div className="manual-group-label">本页大纲</div>
              <ul>
                {outlineItems.map((item) => (
                  <li
                    key={`${item.id}-${item.occurrence}`}
                    className={`lv${item.level}${activeHeading === item.id ? " active" : ""}`}
                  >
                    <button
                      type="button"
                      title={item.text}
                      onClick={() => jumpTo(item.text, item.occurrence)}
                    >
                      {item.text}
                    </button>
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
