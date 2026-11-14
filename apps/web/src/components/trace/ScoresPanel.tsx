/** Scores + Comments 面板（对齐 Langfuse 的标注体系）。
 *
 * 三种打分类型：
 *   NUMERIC      数字（0-1 / 1-5），可聚合求均值
 *   BOOLEAN      true / false
 *   CATEGORICAL  分类（`friendly` / `terse` …）
 *
 * `span_id` 为空 = 打在整条 trace 上。
 */

import { useCallback, useEffect, useState } from "react";

import { api } from "../../api/client";
import type { CommentOut, ScoreOut, ScoreType } from "../../api/types";

const TYPE_LABEL: Record<ScoreType, string> = {
  NUMERIC: "数值",
  BOOLEAN: "布尔",
  CATEGORICAL: "分类",
};

export function ScoresPanel({
  traceId,
  spanId,
  focus,
  onChanged,
}: {
  traceId: string;
  spanId: string | null;
  /** `'score'` / `'comment'` —— 从头部按钮进来时聚焦对应表单 */
  focus?: "score" | "comment" | null;
  onChanged?: () => void;
}) {
  const [scores, setScores] = useState<ScoreOut[]>([]);
  const [comments, setComments] = useState<CommentOut[]>([]);
  const [name, setName] = useState("");
  const [type, setType] = useState<ScoreType>("NUMERIC");
  const [numValue, setNumValue] = useState("");
  const [strValue, setStrValue] = useState("");
  const [note, setNote] = useState("");
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    if (!traceId) return;
    try {
      // **同时按 trace 和 span 查**：整条 run 的分和这个 span 的分都要看到
      const [all, mine] = await Promise.all([
        api.listScores({ traceId }),
        spanId ? api.listScores({ traceId, spanId }) : Promise.resolve({ items: [] }),
      ]);
      const merged = [...mine.items];
      for (const item of all.items) {
        if (!merged.some((m) => m.id === item.id)) merged.push(item);
      }
      setScores(merged);

      const [cAll, cMine] = await Promise.all([
        api.listComments({ traceId }),
        spanId
          ? api.listComments({ traceId, spanId })
          : Promise.resolve({ items: [] }),
      ]);
      const cm = [...cMine.items];
      for (const item of cAll.items) {
        if (!cm.some((m) => m.id === item.id)) cm.push(item);
      }
      setComments(cm);
      setError(null);
    } catch (exc) {
      setError(String(exc));
    }
  }, [traceId, spanId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const submitScore = useCallback(async () => {
    if (!name.trim()) {
      setError("指标名不能为空");
      return;
    }
    try {
      await api.createScore({
        trace_id: traceId,
        span_id: spanId,
        name: name.trim(),
        data_type: type,
        value: type === "NUMERIC" ? Number(numValue) : null,
        string_value: type === "NUMERIC" ? null : strValue,
        comment: note,
      });
      setName("");
      setNumValue("");
      setStrValue("");
      setNote("");
      await reload();
      onChanged?.();
    } catch (exc) {
      setError(String(exc));
    }
  }, [name, type, numValue, strValue, note, traceId, spanId, reload, onChanged]);

  const submitComment = useCallback(async () => {
    if (!text.trim()) return;
    try {
      await api.createComment({ trace_id: traceId, span_id: spanId, text: text.trim() });
      setText("");
      await reload();
      onChanged?.();
    } catch (exc) {
      setError(String(exc));
    }
  }, [text, traceId, spanId, reload, onChanged]);

  return (
    <div className="scores-panel">
      {error && <p className="panel-error">{error}</p>}

      <h5>
        评分 {scores.length > 0 && <em>{scores.length}</em>}
        <span className="menu-hint">
          {spanId ? "打在选中的 span 上" : "打在整条 run 上"}
        </span>
      </h5>

      {scores.length > 0 && (
        <ul className="score-list">
          {scores.map((item) => (
            <li key={item.id} className={item.span_id ? "on-span" : ""}>
              <code>{item.name}</code>
              <span className={`score-value ${item.data_type}`}>
                {item.data_type === "NUMERIC" ? item.value : item.string_value}
              </span>
              <em className="score-type">{TYPE_LABEL[item.data_type]}</em>
              {item.comment && <span className="score-note">{item.comment}</span>}
              <span className="spacer" />
              <button
                type="button"
                className="btn btn-ghost"
                onClick={async () => {
                  await api.deleteScore(item.id);
                  await reload();
                  onChanged?.();
                }}
              >
                删
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="score-form" data-focus={focus === "score" ? "1" : undefined}>
        <input
          className="sf-name"
          placeholder="指标名，如 accuracy"
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <select
          className="sf-type"
          value={type}
          onChange={(event) => setType(event.target.value as ScoreType)}
        >
          {(["NUMERIC", "BOOLEAN", "CATEGORICAL"] as ScoreType[]).map((key) => (
            <option key={key} value={key}>
              {TYPE_LABEL[key]}
            </option>
          ))}
        </select>
        {type === "NUMERIC" ? (
          <input
            className="sf-value"
            type="number"
            step="0.01"
            placeholder="0.9"
            value={numValue}
            onChange={(event) => setNumValue(event.target.value)}
          />
        ) : type === "BOOLEAN" ? (
          <select
            className="sf-value"
            value={strValue}
            onChange={(event) => setStrValue(event.target.value)}
          >
            <option value="">选…</option>
            <option value="true">true</option>
            <option value="false">false</option>
          </select>
        ) : (
          <input
            className="sf-value"
            placeholder="friendly"
            value={strValue}
            onChange={(event) => setStrValue(event.target.value)}
          />
        )}
        <input
          className="sf-note"
          placeholder="备注（可选）"
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
        <button type="button" className="btn btn-primary" onClick={() => void submitScore()}>
          打分
        </button>
      </div>

      <h5 className="comments-head">
        评论 {comments.length > 0 && <em>{comments.length}</em>}
      </h5>
      {comments.length > 0 && (
        <ul className="comment-list">
          {comments.map((item) => (
            <li key={item.id} className={item.span_id ? "on-span" : ""}>
              <span className="comment-author">{item.user_id}</span>
              <span className="comment-text">{item.text}</span>
              <span className="spacer" />
              <button
                type="button"
                className="btn btn-ghost"
                onClick={async () => {
                  await api.deleteComment(item.id);
                  await reload();
                  onChanged?.();
                }}
              >
                删
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="comment-form" data-focus={focus === "comment" ? "1" : undefined}>
        <input
          placeholder="写一句评论…"
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void submitComment();
            }
          }}
        />
        <button type="button" className="btn" onClick={() => void submitComment()}>
          发送
        </button>
      </div>
    </div>
  );
}
