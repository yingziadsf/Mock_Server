/** 无头像时的文字回退：取名称的第一个「词」。
 *
 *  规则（与用户需求对齐——「默认使用用户名称第一个词作为头像」）：
 *    - 按空白切分取第一词：英文 "John Smith" → "John"；
 *    - 中文姓名无空白，整名即一词，两字以内（如 "张三"）直接展示；
 *    - 超过两字符的词缩为首字符，避免小尺寸圆形头像内文字溢出。
 *  传入空值返回 "?"（数据未加载时的占位）。
 */
export function avatarText(name) {
  const s = String(name || '').trim();
  if (!s) return '?';
  const word = s.split(/\s+/)[0];
  return word.length > 2 ? word[0] : word;
}
