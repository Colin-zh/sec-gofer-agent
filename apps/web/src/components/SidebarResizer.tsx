/** 侧栏与主区之间的拖拽分隔条。
 *
 * 用 `pointerdown` + `setPointerCapture`：指针移出分隔条 1px 就丢事件是
 * `mousemove` 方案的经典 bug —— 拖动时鼠标总会跑偏。
 *
 * 双击 = 恢复默认宽度（用户拖窄了找不回来的出口）。
 */

import { useCallback, useRef } from "react";

import { useLayout } from "../ui/layout";

export function SidebarResizer() {
  const { sidebarOpen, sidebarWidth, setSidebarWidth } = useLayout();
  const dragging = useRef<{ startX: number; startWidth: number } | null>(null);

  const onPointerDown = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      event.preventDefault();
      event.currentTarget.setPointerCapture(event.pointerId);
      dragging.current = { startX: event.clientX, startWidth: sidebarWidth };
    },
    [sidebarWidth],
  );

  const onPointerMove = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      const state = dragging.current;
      if (state === null) return;
      setSidebarWidth(state.startWidth + (event.clientX - state.startX));
    },
    [setSidebarWidth],
  );

  const stop = useCallback((event: React.PointerEvent<HTMLDivElement>) => {
    dragging.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }, []);

  const reset = useCallback(() => setSidebarWidth(248), [setSidebarWidth]);

  if (!sidebarOpen) return null;

  return (
    <div
      className="sidebar-resizer"
      role="separator"
      aria-orientation="vertical"
      aria-label="调整侧边栏宽度"
      title="拖动调整宽度 · 双击恢复默认"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={stop}
      onPointerCancel={stop}
      onDoubleClick={reset}
    />
  );
}
