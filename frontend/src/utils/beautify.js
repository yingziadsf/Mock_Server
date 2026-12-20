/**
 * 编辑器「美化」按钮的格式化实现。
 *
 * 语言策略（全部离线，无外部服务）：
 * - json        ：JSON.parse + stringify（精确）；带 ${占位符} 等非严格 JSON
 *                 解析失败时回退 js-beautify（按 JS 对象字面量缩进）
 * - html / xml  ：js-beautify html 格式化
 * - javascript  ：js-beautify js 格式化
 * - python      ：安全子集——tab 转 4 空格、去行尾空白、连续空行折叠到最多 2 行、
 *                 结尾统一单个换行。刻意不做缩进重排：Python 缩进是语法的一部分，
 *                 无完整语法分析的「智能缩进」可能直接改坏脚本。
 * - plaintext / auto / text / csv：内容嗅探——JSON / JS 对象 / HTML 之外不支持，
 *                 返回 null 由调用方提示。
 *
 * 返回值约定：格式化后的字符串；内容无需/无法格式化时返回 null。
 */
import { js as beautifyJs, html as beautifyHtml } from 'js-beautify';

const JS_OPTS = { indent_size: 2 };
const HTML_OPTS = { indent_size: 2 };

/** JSON 严格格式化；解析失败返回 null（不抛出） */
function tryFormatJson(text) {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return null;
  }
}

/** Python 安全美化（仅空白归一，不改缩进结构） */
function formatPython(text) {
  const lines = text.replace(/\t/g, '    ').split('\n').map((l) => l.replace(/\s+$/, ''));
  const out = [];
  let blank = 0;
  for (const line of lines) {
    if (line === '') {
      blank += 1;
      // PEP 8 / black 风格：最多保留 2 个连续空行
      if (blank > 2) continue;
    } else {
      blank = 0;
    }
    out.push(line);
  }
  // 去掉尾部空行，统一以单个换行结尾
  while (out.length && out[out.length - 1] === '') out.pop();
  return out.join('\n') + '\n';
}

export function formatCode(text, language) {
  if (text === null || text === undefined) return null;
  const trimmed = String(text).trim();
  if (!trimmed) return null;

  switch (language) {
    case 'python':
      return formatPython(text);
    case 'json': {
      const json = tryFormatJson(text);
      // 模板占位符（${x}）等非严格 JSON 交给 JS 格式化器（对象字面量口径）
      return json !== null ? json : beautifyJs(text, JS_OPTS);
    }
    case 'html':
    case 'xml':
      return beautifyHtml(text, HTML_OPTS);
    case 'javascript':
      return beautifyJs(text, JS_OPTS);
    default: {
      // auto / text / csv / plaintext：按内容嗅探
      if (/^[[{]/.test(trimmed)) {
        const json = tryFormatJson(text);
        return json !== null ? json : beautifyJs(text, JS_OPTS);
      }
      if (/^</.test(trimmed)) return beautifyHtml(text, HTML_OPTS);
      return null;
    }
  }
}
