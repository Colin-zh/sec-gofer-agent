/** 功能占位页：诚实地说明「页面有了、数据源待接」。 */

import { BackToChatButton } from "../components/BackToChatButton";
import { Icon } from "../components/Icon";

interface Props {
  title: string;
  icon: string;
  /** 这个页面将来接哪个 server API / SDK 能力 */
  source: string;
  /** 对齐 sec-desktop 的哪个页面 */
  desktop: string;
  /** 这个页面要做什么（分条） */
  features: string[];
}

export function PlaceholderPage({
  title,
  icon,
  source,
  desktop,
  features,
}: Props) {
  return (
    <div className="placeholder-page">
      <header className="placeholder-head">
        <span className="placeholder-icon">
          <Icon name={icon} size={22} />
        </span>
        <div>
          <h1>{title}</h1>
          <p>
            数据源：<code>{source}</code> · 对齐 desktop 的{" "}
            <code>{desktop}</code>
          </p>
        </div>
        <span className="spacer" />
        <span className="badge badge-muted">接口待接</span>
        {/* 返回**之前那个对话**（不是刷新，也不是浏览器后退 —— 见 last_session.ts） */}
        <BackToChatButton />
      </header>

      <div className="placeholder-body">
        <p className="placeholder-note">
          这个页面的路由和布局已经就位，<strong>数据接口还没实现</strong>。
          下面是要做的事：
        </p>
        <ul className="placeholder-list">
          {features.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
        <p className="placeholder-hint">
          契约见 <code>docs/notes/SecGoferServer/api.md</code>； desktop
          的对应实现在 <code>sec-main/sec/apps/desktop/</code>。
        </p>
      </div>
    </div>
  );
}
