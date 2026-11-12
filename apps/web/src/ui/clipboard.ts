/** 复制到剪贴板：`navigator.clipboard` 失败时降级到 `execCommand`。
 *
 * `navigator.clipboard` 在三种情况下会抛（真实环境会遇到的）：
 * ① 非安全上下文（http + 非 localhost）
 * ② 权限被拒（无用户手势触发，或被策略禁掉）
 * ③ 页面未聚焦
 *
 * `execCommand("copy")` 虽然被标 deprecated，但**只有它在这些情况下还能用**。
 */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // 降级路径：临时 textarea + 选中 + execCommand
  }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    // 固定在视口外：避免页面跳动，且不能 `display:none`（那样选不中）
    area.style.position = "fixed";
    area.style.top = "-9999px";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  } catch {
    return false;
  }
}
