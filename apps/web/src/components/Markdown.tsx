/** markdown 渲染（全站统一入口）。
 *
 *  之前 `manual.tsx` / `MessageList.tsx` / `trace.tsx` 各自塞 `<ReactMarkdown>`；
 *  这里收口成一个组件，好处是「特殊块」只需实现一次：
 *  - `mermaid` → ```mermaid 代码块渲染成 SVG（默认关，见下方说明）
 *  - `internalPrefix` → 该前缀的链接走 SPA 路由，其余外链新标签打开
 */

import { Children, isValidElement, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Link } from "react-router-dom";

import { Mermaid } from "./Mermaid";

interface Props {
  children: string;
  /** 开启 ```mermaid 渲染。默认关：聊天流式输出时每帧都去尝试渲染没必要，也很贵 */
  mermaid?: boolean;
  /** 以它开头的链接用 `<Link>` 跳转（如 `/manual/`），避免整页刷新 */
  internalPrefix?: string;
}

export function Markdown({
  children,
  mermaid = false,
  internalPrefix,
}: Props) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        a: ({ href, children: label }) =>
          internalPrefix && href?.startsWith(internalPrefix) ? (
            <Link to={href}>{label}</Link>
          ) : (
            <a href={href} target="_blank" rel="noreferrer">
              {label}
            </a>
          ),

        // 代码块：靠一层 `<pre>` 判断语言。命中 mermaid 就把整个 `<pre>` 换掉
        // （不能只换 `code`，否则会变成 `<pre><div>` 那种脏结构）
        pre: ({ children: block }) => {
          const first = Children.toArray(block)[0];
          if (
            mermaid &&
            isValidElement<{ className?: string; children?: ReactNode }>(
              first,
            ) &&
            /language-mermaid/.test(first.props.className ?? "")
          ) {
            return <Mermaid code={String(first.props.children ?? "").trim()} />;
          }
          return <pre>{block}</pre>;
        },
      }}
    >
      {children}
    </ReactMarkdown>
  );
}
