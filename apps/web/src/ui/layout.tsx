/** 布局级状态：侧栏收起与否 + 侧栏宽度。
 *
 * 侧栏和聊天页是兄弟节点（都在 `main.tsx` 的 `.app` 里），而「收起侧栏」的
 * 按钮在聊天页的 header 上（对齐 desktop 的 `_sidebar_toggle`）。
 * 用 Context 而不是逐层传 props：将来 trace / rules 页也要这个按钮。
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

/** 侧栏宽度边界（px）。desktop 是 220–310，web 放宽一点，窄屏也能拖。 */
export const SIDEBAR_MIN = 190;
export const SIDEBAR_MAX = 460;
const SIDEBAR_DEFAULT = 248;
const WIDTH_KEY = "sec:sidebar-width";

interface LayoutState {
  sidebarOpen: boolean;
  toggleSidebar: () => void;
  /** 当前侧栏宽度（px）。用户拖过分隔条后从 localStorage 恢复。 */
  sidebarWidth: number;
  setSidebarWidth: (width: number) => void;
}

const LayoutContext = createContext<LayoutState>({
  sidebarOpen: true,
  toggleSidebar: () => undefined,
  sidebarWidth: SIDEBAR_DEFAULT,
  setSidebarWidth: () => undefined,
});

function clampWidth(width: number): number {
  return Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, Math.round(width)));
}

function readStoredWidth(): number {
  try {
    const raw = window.localStorage.getItem(WIDTH_KEY);
    const parsed = raw === null ? Number.NaN : Number.parseInt(raw, 10);
    return Number.isFinite(parsed) ? clampWidth(parsed) : SIDEBAR_DEFAULT;
  } catch {
    return SIDEBAR_DEFAULT;
  }
}

export function LayoutProvider({ children }: { children: React.ReactNode }) {
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sidebarWidth, setWidthState] = useState(readStoredWidth);

  const toggleSidebar = useCallback(() => setSidebarOpen((open) => !open), []);

  const setSidebarWidth = useCallback((width: number) => {
    setWidthState(clampWidth(width));
  }, []);

  // 拖完才写 localStorage（拖动过程中每帧都写会卡）
  useEffect(() => {
    try {
      window.localStorage.setItem(WIDTH_KEY, String(sidebarWidth));
    } catch {
      // 隐私模式忽略
    }
  }, [sidebarWidth]);

  const value = useMemo(
    () => ({ sidebarOpen, toggleSidebar, sidebarWidth, setSidebarWidth }),
    [sidebarOpen, toggleSidebar, sidebarWidth, setSidebarWidth],
  );
  return (
    <LayoutContext.Provider value={value}>{children}</LayoutContext.Provider>
  );
}

export function useLayout(): LayoutState {
  return useContext(LayoutContext);
}
