/** mermaid 图：把 md 里的 ```mermaid 代码块渲染成真正的 SVG。
 *
 * - **动态 import**：mermaid 打包后 1MB+，只有真遇到图才加载（独立 chunk），
 *   没图的文档不付这个代价。
 * - **securityLevel: "strict"**：文档内容当纯文本处理，标签里写 HTML 不会被执行。
 * - 渲染失败**不吞掉**：退回代码块 + 显示错误，方便发现文档里画错的图。
 */

import { useEffect, useId, useState } from "react";

type MermaidApi = {
  initialize: (config: Record<string, unknown>) => void;
  render: (id: string, code: string) => Promise<{ svg: string }>;
};

let loading: Promise<MermaidApi> | null = null;

/** 首次用到时初始化一次（主题跟随应用的亮色配色，别用 mermaid 默认那套紫绿）。 */
function loadMermaid(): Promise<MermaidApi> {
  if (!loading) {
    loading = import("mermaid").then((mod) => {
      const mermaid = mod.default as unknown as MermaidApi;
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        theme: "base",
        fontFamily:
          '-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif',
        themeVariables: {
          background: "#ffffff",
          primaryColor: "#edf2fa",
          primaryTextColor: "#202124",
          primaryBorderColor: "#cbdbf7",
          secondaryColor: "#f1f3f5",
          tertiaryColor: "#f7f8fa",
          lineColor: "#59616d",
          textColor: "#202124",
          mainBkg: "#edf2fa",
          nodeBorder: "#cbdbf7",
          clusterBkg: "#f7f8fa",
          clusterBorder: "#d9dde3",
          edgeLabelBackground: "#ffffff",
          fontSize: "13px",
        },
        flowchart: { curve: "basis", htmlLabels: false },
      });
      return mermaid;
    });
  }
  return loading;
}

export function Mermaid({ code }: { code: string }) {
  const rawId = useId();
  // mermaid 生成的 id 会进 DOM/选择器，冒号不合法（useId 产出 `:r1:` 这种）
  const id = `mmd-${rawId.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const [svg, setSvg] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setError(null);
    setSvg("");
    void loadMermaid()
      .then((mermaid) => mermaid.render(id, code))
      .then((result) => {
        if (alive) setSvg(result.svg);
      })
      .catch((exc: unknown) => {
        if (alive) setError(exc instanceof Error ? exc.message : String(exc));
      });
    return () => {
      alive = false;
    };
  }, [code, id]);

  if (error) {
    return (
      <div className="mermaid-error">
        <div className="mermaid-error-head">图表渲染失败：{error}</div>
        <pre>
          <code>{code}</code>
        </pre>
      </div>
    );
  }
  if (!svg) return <div className="mermaid-loading">正在渲染图表…</div>;
  // `securityLevel: "strict"` 已经过滤了 mermaid 输出里的脚本/事件属性
  return (
    <div
      className="mermaid-figure"
      dangerouslySetInnerHTML={{ __html: svg }}
    />
  );
}
