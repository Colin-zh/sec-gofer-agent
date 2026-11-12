/** 管理类页面的统一外壳：图标 + 标题 + 副标题 + 返回按钮 + 内容区。
 *
 * 和 `placeholder.tsx` 的区别：那个是「接口待接」的占位，这个是**有数据**的页面。
 * 版式一致（`.placeholder-head`），因为用户从侧栏进来时期望同一个位置有同一个返回键。
 */

import type { ReactNode } from "react";

import { BackToChatButton } from "./BackToChatButton";
import { Icon } from "./Icon";

interface Props {
  title: string;
  icon: string;
  subtitle: string;
  /** 右侧额外操作（刷新等），放在返回按钮左边 */
  actions?: ReactNode;
  children: ReactNode;
}

export function Panel({ title, icon, subtitle, actions, children }: Props) {
  return (
    <div className="panel-page">
      <header className="placeholder-head">
        <span className="placeholder-icon">
          <Icon name={icon} size={22} />
        </span>
        <div>
          <h1>{title}</h1>
          <p>{subtitle}</p>
        </div>
        <span className="spacer" />
        {actions}
        <BackToChatButton />
      </header>
      <div className="panel-body">{children}</div>
    </div>
  );
}
