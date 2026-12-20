/* 终端 Ctrl+C 语义：有选区（或 Ctrl+Shift+C）复制；无选区发送 SIGINT。
 * 输入框内保留浏览器原生复制语义；任何模式都不再用 Ctrl+C 关闭会话。 */
export function resolveCtrlCAction({ shiftKey = false, hasSelection = false, editable = false } = {}) {
  if (editable) return 'native';
  return shiftKey || hasSelection ? 'copy' : 'interrupt';
}
