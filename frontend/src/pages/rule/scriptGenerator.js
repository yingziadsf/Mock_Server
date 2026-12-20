/**
 * 从请求报文自动生成取值脚本：解析 + 生成内核（纯函数，无 UI 依赖）。
 * 供 GenScriptDialog.vue 使用；生成的脚本与 scriptTemplates.js 同风格
 * （沙箱 request / soap / parse API，★ 注释标注可按需调整处）。
 *
 * 输入：用户粘贴的请求体（原始报文）、请求头（Key: Value 行或 JSON 对象）、
 *       查询参数（a=1&b=2 或 JSON 对象）。
 * 输出：字段清单（含嵌套路径，如 order.items[0].sku）与按勾选字段生成的脚本。
 *
 * 解析与沙箱 parse 助手同构：JSON 用 JSON.parse；XML/SOAP 用 DOMParser，
 * 去命名空间、同名重复元素合为 list、混合文本用 #text 键（对齐
 * soap_helper._children_to_params 语义）；表单用 URLSearchParams。
 */

/* ── 格式识别 ─────────────────────────────────────────── */
export const FORMAT_LABEL = {
  json: 'JSON', soap: 'SOAP', xml: 'XML', form: '表单', text: '纯文本', none: '空',
};

export function detectFormat(bodyText) {
  const t = (bodyText || '').trim();
  if (!t) return 'none';
  if (t.startsWith('{') || t.startsWith('[')) return 'json';
  if (t.startsWith('<')) {
    if (/<[\w:.-]*Envelope[\s>]/i.test(t) && /<[\w:.-]*Body[\s>]/i.test(t)) return 'soap';
    return 'xml';
  }
  // 表单：首行 a=1&b=2（或单个 a=1）
  const first = t.split(/\r?\n/)[0].trim();
  if (/^[^=&\s]+=[^&]*(&[^=&\s]+=[^&]*)*$/.test(first)) return 'form';
  return 'text';
}

/* ── 请求头 / 查询参数输入解析 ─────────────────────────── */
export function parseHeadersInput(text) {
  const t = (text || '').trim();
  if (!t) return [];
  if (t.startsWith('{')) {
    try {
      const o = JSON.parse(t);
      return Object.entries(o).map(([k, v]) => ({ key: String(k), value: String(v) }));
    } catch {
      return [];
    }
  }
  const out = [];
  for (const line of t.split(/\r?\n/)) {
    const m = line.match(/^([^:]+):\s*(.*)$/);
    if (m) out.push({ key: m[1].trim(), value: m[2].trim() });
  }
  return out;
}

export function parseQueryInput(text) {
  let t = (text || '').trim().replace(/^\?/, '');
  if (!t) return [];
  if (t.startsWith('{')) {
    try {
      const o = JSON.parse(t);
      return Object.entries(o).map(([k, v]) => ({ key: String(k), value: String(v) }));
    } catch {
      return [];
    }
  }
  try {
    return Array.from(new URLSearchParams(t)).map(([k, v]) => ({ key: k, value: v }));
  } catch {
    return [];
  }
}

/* ── XML → 参数 dict（对齐沙箱 parse.xml / soap.parse 语义） ──
   元素只有文本 → 字符串；有子元素 → dict（混有文本时文本进 "#text"）；
   同名兄弟元素 → list；子元素名去命名空间前缀。 */
function xmlElemValue(el, depth) {
  if (depth > 32) return {};
  const kids = Array.from(el.children);
  if (kids.length === 0) return el.textContent;
  const params = {};
  let directText = '';
  for (const node of Array.from(el.childNodes)) {
    if (node.nodeType === 3) directText += node.textContent;
  }
  for (const kid of kids) {
    const name = kid.localName || kid.tagName.replace(/^.*:/, '');
    const val = xmlElemValue(kid, depth + 1);
    if (Object.prototype.hasOwnProperty.call(params, name)) {
      if (Array.isArray(params[name])) params[name].push(val);
      else params[name] = [params[name], val];
    } else {
      params[name] = val;
    }
  }
  const text = directText.trim();
  if (text) params['#text'] = text;
  return params;
}

/* ── 值遍历 → 字段清单 ───────────────────────────────────
   对象逐键下钻；数组只取第一个元素的下标路径（[0]），
   且仅当元素是对象/数组时下钻（标量数组整体作为一个字段）。 */
function walkValue(value, segments, push) {
  if (Array.isArray(value)) {
    if (value.length === 0) { push(segments, value); return; }
    const first = value[0];
    if (first !== null && typeof first === 'object') {
      walkValue(first, [...segments, { type: 'index', idx: 0 }], push);
    } else {
      push(segments, value);
    }
    return;
  }
  if (value !== null && typeof value === 'object') {
    const keys = Object.keys(value);
    if (keys.length === 0) { push(segments, value); return; }
    for (const k of keys) {
      walkValue(value[k], [...segments, { type: 'key', key: k }], push);
    }
    return;
  }
  push(segments, value);
}

/* ── 变量命名 ─────────────────────────────────────────── */
const RESERVED_NAMES = new Set([
  // Python 关键字 / 常用内置
  'False', 'None', 'True', 'and', 'as', 'assert', 'async', 'await', 'break',
  'class', 'continue', 'def', 'del', 'elif', 'else', 'except', 'finally',
  'for', 'from', 'global', 'if', 'import', 'in', 'is', 'lambda', 'nonlocal',
  'not', 'or', 'pass', 'raise', 'return', 'try', 'while', 'with', 'yield',
  'list', 'dict', 'str', 'int', 'float', 'bool', 'len', 'print',
  // 生成脚本内的局部变量
  'request', 'response', 'data', 'info', 'params', 'header',
]);

function sanitizeName(raw) {
  let n = String(raw).replace(/[^\p{L}\p{N}_]+/gu, '_').replace(/_+/g, '_');
  if (!n) n = 'field';
  if (/^\d/.test(n)) n = '_' + n;
  if (RESERVED_NAMES.has(n)) n = n + '_';
  return n;
}

function segmentName(seg) {
  return seg.type === 'key' ? seg.key : String(seg.idx);
}

/* ── 报文 → 字段清单 ─────────────────────────────────────
   字段形状：{ kind, path, name, sample, segments, depth }
   kind：body / soap_header / header / query */
export function extractFields({ body, headers, query }) {
  const format = detectFormat(body);
  const fields = [];
  const usedNames = new Set();
  let error = '';

  function push(kind, segments, value, pathPrefix) {
    const path = pathPrefix + segments.map((s) =>
      s.type === 'key' ? s.key : `[${s.idx}]`
    ).join('.').replace(/\.\[/g, '[');
    const rawName = (pathPrefix + segments.map(segmentName).join('_'))
      .replace(/[^\p{L}\p{N}_]+/gu, '_') || 'body';
    let name = sanitizeName(rawName);
    while (usedNames.has(name)) name = name + '_';
    usedNames.add(name);
    let sample;
    try { sample = JSON.stringify(value); } catch { sample = String(value); }
    if (sample === undefined) sample = String(value);
    if (sample.length > 40) sample = sample.slice(0, 40) + '…';
    fields.push({
      kind,
      path: path || pathPrefix.replace(/\.$/, '') || 'body',
      name,
      sample,
      segments,
      depth: Math.max(0, segments.length - 1),
    });
  }

  const bodyText = (body || '').trim();
  if (bodyText && format !== 'none') {
    if (format === 'json') {
      try {
        walkValue(JSON.parse(bodyText), [], (segs, v) => push('body', segs, v, ''));
      } catch (e) {
        error = 'JSON 解析失败：' + e.message;
      }
    } else if (format === 'xml' || format === 'soap') {
      const doc = new DOMParser().parseFromString(bodyText, 'application/xml');
      const bad = doc.getElementsByTagName('parsererror').length > 0
        || !doc.documentElement
        || doc.documentElement.localName === 'parsererror';
      if (bad) {
        error = 'XML 解析失败，请检查报文是否完整';
      } else if (format === 'soap') {
        const env = doc.documentElement;
        const find = (name) => Array.from(env.children)
          .find((c) => (c.localName || '').toLowerCase() === name);
        const bodyEl = find('body');
        const bodyFirst = bodyEl ? Array.from(bodyEl.children)[0] : null;
        if (bodyFirst) {
          walkValue(xmlElemValue(bodyFirst, 0), [], (segs, v) => push('body', segs, v, ''));
        }
        const headerEl = find('header');
        const headerFirst = headerEl ? Array.from(headerEl.children)[0] : null;
        if (headerFirst) {
          walkValue(xmlElemValue(headerFirst, 0), [],
            (segs, v) => push('soap_header', segs, v, 'header.'));
        }
      } else {
        walkValue(xmlElemValue(doc.documentElement, 0), [], (segs, v) => push('body', segs, v, ''));
      }
    } else if (format === 'form') {
      // 同名重复字段合为 list（对齐沙箱 parse.form 语义）
      const merged = new Map();
      for (const { key, value } of parseQueryInput(bodyText)) {
        if (merged.has(key)) {
          const prev = merged.get(key);
          merged.set(key, Array.isArray(prev) ? [...prev, value] : [prev, value]);
        } else {
          merged.set(key, value);
        }
      }
      for (const [key, value] of merged) {
        push('body', [{ type: 'key', key }], value, '');
      }
    } else {
      push('body', [], bodyText, '');
    }
  }

  for (const { key, value } of parseHeadersInput(headers)) {
    const name = sanitizeName(key.toLowerCase());
    let finalName = name;
    while (usedNames.has(finalName)) finalName = finalName + '_';
    usedNames.add(finalName);
    let sample = String(value);
    if (sample.length > 40) sample = sample.slice(0, 40) + '…';
    fields.push({
      kind: 'header', path: 'headers.' + key, name: finalName, sample,
      segments: [{ type: 'key', key }], depth: 0,
    });
  }

  const seenQuery = new Set();
  for (const { key, value } of parseQueryInput(query)) {
    if (seenQuery.has(key)) continue; // 重复查询参数取第一个
    seenQuery.add(key);
    const name = sanitizeName(key);
    let finalName = name;
    while (usedNames.has(finalName)) finalName = finalName + '_';
    usedNames.add(finalName);
    let sample = String(value);
    if (sample.length > 40) sample = sample.slice(0, 40) + '…';
    fields.push({
      kind: 'query', path: 'query.' + key, name: finalName, sample,
      segments: [{ type: 'key', key }], depth: 0,
    });
  }

  return { format, fields, error };
}

/* ── 取值表达式：嵌套安全链 ────────────────────────────
   order.id        → (data.get("order") or {}).get("id")
   items[0].sku    → ((data.get("items") or [{}])[0] or {}).get("sku")
   缺键 / null / 空数组均安全返回 None，不抛异常。 */
function chainExpr(segments, root) {
  let expr = root;
  for (let i = 0; i < segments.length; i++) {
    const seg = segments[i];
    const last = i === segments.length - 1;
    const next = segments[i + 1];
    if (seg.type === 'key') {
      const keyLit = JSON.stringify(seg.key);
      if (last) expr = `${expr}.get(${keyLit})`;
      else if (next.type === 'index') expr = `(${expr}.get(${keyLit}) or [{}])`;
      else expr = `(${expr}.get(${keyLit}) or {})`;
    } else {
      if (i > 0 && segments[i - 1].type === 'key') expr = `${expr}[${seg.idx}]`;
      else expr = `(${expr} or [{}])[${seg.idx}]`;
      if (!last) expr = `(${expr} or {})`;
    }
  }
  return expr;
}

/* ── 脚本生成 ─────────────────────────────────────────── */
export function generateScript(fields, format) {
  const L = [];
  const label = FORMAT_LABEL[format] || format;
  const sep = /[A-Za-z0-9]$/.test(label) ? ' ' : '';
  L.push('def handle(request):');
  L.push(`    """从请求报文自动生成的取值脚本（${label}${sep}报文）。`);
  L.push('    字段按示例报文提取，★ 处可按需调整；返回的 dict 可在');
  L.push('    「响应模板」中以 ${变量名} 引用，没配响应模板时直接作为 JSON 响应。"""');

  const bodyFields = fields.filter((f) => f.kind === 'body');
  const soapHeaderFields = fields.filter((f) => f.kind === 'soap_header');
  const headerFields = fields.filter((f) => f.kind === 'header');
  const queryFields = fields.filter((f) => f.kind === 'query');

  // —— 解析段（按格式） ——
  L.push('');
  if (format === 'json') {
    L.push('    data = request.json()');
  } else if (format === 'form') {
    L.push('    info = parse.form(request.body)');
    L.push('    if not info["ok"]:');
    L.push('        return {"error": info["error"]}');
    L.push('    data = info["data"]');
  } else if (format === 'xml') {
    L.push('    info = parse.xml(request.body)');
    L.push('    if not info["ok"]:');
    L.push('        return {"error": info["error"]}');
    L.push('    data = info["data"]');
  } else if (format === 'soap') {
    L.push('    info = soap.parse(request.body)');
    L.push('    if not info["ok"]:');
    L.push('        return {"error": info["error"]}');
    L.push('    params = info["params"]');
    L.push('    header = info["header"]');
    L.push('    # 需要 SOAP 应答时参考「插入模板 → SOAP 请求」用 soap.response(...) 生成报文');
  } else {
    L.push('    # 未识别的报文格式：整段请求体作为 request.body 提取');
  }

  // —— 取值段 ——
  const emitField = (f) => {
    const cmt = `# ★ ${f.path}  示例: ${f.sample}`;
    if (f.kind === 'header') {
      const key = f.segments[0].key;
      const low = key.toLowerCase();
      const expr = key === low
        ? `request.headers.get(${JSON.stringify(key)})`
        : `request.headers.get(${JSON.stringify(key)}, request.headers.get(${JSON.stringify(low)}))`;
      L.push(`    ${f.name} = ${expr}  ${cmt}（真实请求头名为小写，两种写法都兼容）`);
    } else if (f.kind === 'query') {
      L.push(`    ${f.name} = request.query_params.get(${JSON.stringify(f.segments[0].key)})  ${cmt}`);
    } else if (f.kind === 'soap_header') {
      L.push(`    ${f.name} = ${chainExpr(f.segments, 'header')}  ${cmt}`);
    } else if (format === 'text') {
      L.push(`    ${f.name} = request.body  ${cmt}`);
    } else {
      const root = format === 'soap' ? 'params' : 'data';
      L.push(`    ${f.name} = ${chainExpr(f.segments, root)}  ${cmt}`);
    }
  };

  const groups = [bodyFields, soapHeaderFields, headerFields, queryFields]
    .filter((g) => g.length > 0);
  groups.forEach((g) => {
    L.push('');
    g.forEach(emitField);
  });

  // —— 返回段（dict → 响应模板 ${变量名} / 直接 JSON） ——
  L.push('');
  if (fields.length === 0) {
    L.push('    return {}');
  } else {
    L.push('    return {');
    for (const f of fields) {
      L.push(`        ${JSON.stringify(f.name)}: ${f.name},`);
    }
    L.push('    }');
  }
  return L.join('\n') + '\n';
}
