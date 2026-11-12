/** 「返回之前的对话」按钮。
 *
 * 占位页（`/tools` `/memory` …）和规则页（`/rules`）都靠它回聊天 ——
 * 这些页面本身没有列表或导航，用户进来后唯一的出口就是这里。
 *
 * 语义见 `ui/last_session.ts`：回的是**哪个会话**，不是浏览器上一页。
 */

import { useNavigate } from "react-router-dom";

import { lastSession } from "../ui/last_session";
import { IconButton } from "./IconButton";

export function BackToChatButton() {
  const navigate = useNavigate();
  const previous = lastSession();
  return (
    <IconButton
      icon="return"
      title={previous ? "返回之前的对话" : "开始新对话"}
      onClick={() => navigate(previous ? `/chat/${previous}` : "/chat/new")}
    />
  );
}
