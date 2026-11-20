/** 内联 SVG 图标（复用 sec-main `sec/apps/desktop/assets/*.svg`）。
 *
 * 用 Vite 的 `?raw` 内联，把写死的描边色换成 `currentColor` —— 这样一个图标
 * 在「正常 / hover / active / disabled」下都能跟随文字颜色，不用维护多份。
 *
 * 不引入 `vite-plugin-svgr`：多一个依赖、多一层构建，而 `?raw` 已经够用。
 * 内联的是**仓库内自有资源**，`dangerouslySetInnerHTML` 在这里没有注入风险。
 */

import type { CSSProperties } from "react";

const RAW = import.meta.glob("../assets/icons/*.svg", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

/** 文件名（不含扩展名）→ 原始 SVG 文本 */
const ICONS: Record<string, string> = Object.fromEntries(
  Object.entries(RAW).map(([path, text]) => [
    path.replace(/^.*\/(.+)\.svg$/, "$1"),
    text,
  ]),
);

/** 这些颜色在源 SVG 里是「描边 / 填充」，统一换成语义色 */
const NORMALIZE: [RegExp, string][] = [
  // sec-main 的主图标色 + 近黑
  [/#5b6472/gi, "currentColor"],
  // 侧栏「能力手册」图标：深褐描边跟着文字色，黄色保留当高亮
  [/#6B400D/gi, "currentColor"],
  [/#2c2c2c/gi, "currentColor"],
  [/#231815/gi, "currentColor"],
  [/#3b424d/gi, "currentColor"],
  [/#333333/gi, "currentColor"],
  [/#000000/gi, "currentColor"],
  [/#000\b/gi, "currentColor"],
  // 状态色：保留语义（like-active 用蓝、dislike-active 用红）
  [/#fff\b/gi, "#ffffff"],
];

function normalize(svg: string): string {
  return NORMALIZE.reduce(
    (acc, [pattern, replacement]) => acc.replace(pattern, replacement),
    svg,
  );
}

export type IconName = keyof typeof ICONS | string;

interface Props {
  name: IconName;
  size?: number;
  className?: string;
  style?: CSSProperties;
  /** 无标题图标（装饰性）默认 true；传字符串则作为 `aria-label` */
  label?: string;
}

export function Icon({ name, size = 18, className = "", style, label }: Props) {
  const raw = ICONS[name];
  if (!raw) {
    // 缺图标时留一个占位，而不是静默变空白
    return (
      <span
        className={`icon icon-missing ${className}`}
        style={{ width: size, height: size }}
      />
    );
  }
  return (
    <span
      className={`icon ${className}`}
      style={{ width: size, height: size, ...style }}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      dangerouslySetInnerHTML={{ __html: normalize(raw) }}
    />
  );
}

export function iconNames(): string[] {
  return Object.keys(ICONS).sort();
}
