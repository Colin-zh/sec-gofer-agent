/** 知识库：语料库列表 / 录入文档 / 检索试跑。 */

import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import type { ChunkOut, CorpusOut, DocumentOut, SearchHitOut } from "../api/types";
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
  // 预览：点语料库 → 文档列表 → 点文档 → 分块
  const [docs, setDocs] = useState<DocumentOut[]>([]);
  const [activeCorpus, setActiveCorpus] = useState<string | null>(null);
  const [chunks, setChunks] = useState<ChunkOut[]>([]);
  const [activeDoc, setActiveDoc] = useState<string | null>(null);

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
                <tr
                  key={item.corpus}
                  className={
                    activeCorpus === item.corpus ? "clickable active-row" : "clickable"
                  }
                  onClick={async () => {
                    setActiveDoc(null);
                    setChunks([]);
                    setActiveCorpus(item.corpus);
                    setDocs((await api.listDocuments(item.corpus)).items);
                  }}
                >
                  <td>
                    <code>{item.corpus}</code>
                  </td>
                  <td>{item.documents}</td>
                  <td>{item.chunks}</td>
                  <td>{new Date(item.updated_at * 1000).toLocaleString()}</td>
                  <td className="menu-hint">点开看文档 →</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {activeCorpus && (
        <section>
          <h3>
            预览 · <code>{activeCorpus}</code>
          </h3>
          {docs.length === 0 && <p className="panel-hint">这个语料库下还没有文档。</p>}
          <ul className="memory-list">
            {docs.map((doc) => (
              <li key={doc.document_id}>
                <div className="memory-head">
                  <button
                    type="button"
                    className="btn btn-link"
                    onClick={async () => {
                      setActiveDoc(doc.document_id);
                      setChunks((await api.listChunks(doc.document_id)).items);
                    }}
                  >
                    <code>{doc.document_id}</code>
                  </button>
                  <span className="tag">{doc.chunks} 块</span>
                  <span className="tag ok">{doc.version}</span>
                  <span className="tag">{doc.scope}</span>
                  <span className="spacer" />
                  <time>{new Date(doc.updated_at * 1000).toLocaleString()}</time>
                  <button
                    type="button"
                    className="btn btn-danger"
                    onClick={async () => {
                      await api.deleteDocument(doc.document_id);
                      setActiveCorpus(null);
                      setDocs([]);
                      setChunks([]);
                      await reload();
                    }}
                  >
                    删除
                  </button>
                </div>
                {activeDoc === doc.document_id && (
                  <ol className="chunk-list">
                    {chunks.map((chunk, index) => (
                      <li key={chunk.id || index}>
                        <span className="chunk-index">#{index + 1}</span>
                        {chunk.locator && <span className="tag">{chunk.locator}</span>}
                        <p>{chunk.content}</p>
                      </li>
                    ))}
                  </ol>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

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
