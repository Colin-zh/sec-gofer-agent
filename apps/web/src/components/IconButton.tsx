/** 带图标的按钮：桌面端的工具栏按钮都是这个形态。 */

import type { ButtonHTMLAttributes } from "react";

import { Icon, type IconName } from "./Icon";

interface Props extends Omit<
  ButtonHTMLAttributes<HTMLButtonElement>,
  "children"
> {
  icon: IconName;
  /** 只显示图标（侧栏 / 消息操作）还是「图标 + 文字」（工具栏） */
  label?: string;
  active?: boolean;
  size?: number;
  title: string;
}

export function IconButton({
  icon,
  label,
  active = false,
  size = 18,
  title,
  className = "",
  ...rest
}: Props) {
  return (
    <button
      type="button"
      className={`icon-btn ${label ? "with-label" : ""} ${active ? "active" : ""} ${className}`}
      title={title}
      aria-label={title}
      aria-pressed={active || undefined}
      {...rest}
    >
      <Icon name={icon} size={size} />
      {label && <span>{label}</span>}
    </button>
  );
}
