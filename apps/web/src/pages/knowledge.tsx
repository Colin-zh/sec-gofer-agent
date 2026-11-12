/** 知识库：语料库列表 / 录入文档 / 检索试跑。 */

import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import type { CorpusOut, SearchHitOut } from "../api/types";
import { Panel } from "../components/Panel";
import { IconButton } from "../components/IconButton";

export function KnowledgePage() {
  const [corpora, setCorpora] = useState<CorpusOut[]>([]);
  const [docId, setDocId] = useState("");
  const [corpus, setCorpus] = useState("default");
  const [text, setText] = useState("");
  const [isPublic, setPublic] = useState(true);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SearchHitOut[]>([]);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      setCorpora((await api.listCorpora()).items);
      setError(null);
    } catch (exc) {
      setError(String(exc));
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const ingest = useCallback(async () => {
    if (!docId.trim() || !text.trim()) return;
    try {
      await api.ingest({
        document_id: docId.trim(),
        corpus: corpus.trim() || "default",
        text,
        public: isPublic,
      });
      setDocId("");
      setText("");
      await reload();
    } catch (exc) {
      setError(String(exc));
    }
  }, [corpus, docId, isPublic, reload, text]);

  const search = useCallback(async () => {
    const q = query.trim();
    if (!q) return;
    try {
      setHits((await api.searchKnowledge(q)).items);
      setError(null);
    } catch (exc) {
      setError(String(exc));
    }
  }, [query]);

  return (
    <Panel
      title="知识管理"
      icon="memory"
      subtitle="静态资料（制度 / 手册），分块后进向量 + 关键词双索引"
      actions={
        <IconButton
          icon="reload"
          title="重新加载"
          onClick={() => void reload()}
        />
      }
    >
      <section>
        <h3>语料库</h3>
        {corpora.length === 0 ? (
          <p className="panel-hint">还没有文档。在下面录入一段试试。</p>
        ) : (
          <table className="panel-table">
            <thead>
              <tr>
                <th>语料库</th>
                <th>文档</th>
                <th>分块</th>
                <th>最后更新</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {corpora.map((item) => (
                <tr key={item.corpus}>
                  <td>
                    <code>{item.corpus}</code>
                  </td>
                  <td>{item.documents}</td>
                  <td>{item.chunks}</td>
                  <td>{new Date(item.updated_at * 1000).toLocaleString()}</td>
                  <td />
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section>
        <h3>录入文档</h3>
        <div className="inline-form">
          <input
            value={docId}
            placeholder="document_id（唯一）"
            onChange={(e) => setDocId(e.target.value)}
          />
          <input
            value={corpus}
            placeholder="语料库"
            onChange={(e) => setCorpus(e.target.value)}
          />
          <label className="checkbox">
            <input
              type="checkbox"
              checked={isPublic}
              onChange={(e) => setPublic(e.target.checked)}
            />
            公开（所有人可见）
          </label>
        </div>
        <textarea
          className="panel-textarea"
          value={text}
          rows={5}
          placeholder="粘贴正文…"
          onChange={(event) => setText(event.target.value)}
        />
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => void ingest()}
        >
          录入
        </button>
      </section>

      <section>
        <h3>检索试跑</h3>
        <div className="inline-form">
          <input
            value={query}
            placeholder="输入问题，看命中的 chunk 和分数"
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") void search();
            }}
          />
          <button type="button" className="btn" onClick={() => void search()}>
            检索
          </button>
        </div>
        <ul className="hit-list">
          {hits.map((hit, index) => (
            <li key={`${hit.source_id}-${index}`}>
              <div className="memory-head">
                <code>{hit.source_id.slice(0, 16)}</code>
                {hit.locator && <span className="tag">{hit.locator}</span>}
                <span className="spacer" />
                <span className="span-ms">{hit.score.toFixed(3)}</span>
              </div>
              <p>{hit.content}</p>
            </li>
          ))}
        </ul>
      </section>

      {error && <p className="panel-error">{error}</p>}
    </Panel>
  );
}
