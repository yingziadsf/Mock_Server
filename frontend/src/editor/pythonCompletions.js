/* Python 脚本编辑器智能补全：Monaco CompletionItemProvider 数据源与注册。
 *
 * 词表与后端沙箱同源（勿凭直觉增删）：
 *  - SANDBOX_BUILTINS：沙箱真实可用内置 = RestrictedPython 6.2 safe_builtins
 *    + utility_builtins + print（见 backend/services/script_sandbox.py 的
 *    _build_globals）。max/min/sum/dict/list/enumerate 等常用内置沙箱并未
 *    开放，刻意不联想，避免「补得出来、跑不起来」。
 *  - SANDBOX_API_DOCS：沙箱全局对象 request/response/soap/parse 的成员与
 *    说明，与 ScriptHelp.vue「脚本配置说明」表格共用（单源，改这里两边同步）。 */

export const PYTHON_KEYWORDS = [
  'and', 'as', 'assert', 'async', 'await', 'break', 'class', 'continue',
  'def', 'del', 'elif', 'else', 'except', 'finally', 'for', 'from',
  'global', 'if', 'import', 'in', 'is', 'lambda', 'nonlocal', 'not',
  'or', 'pass', 'raise', 'return', 'try', 'while', 'with', 'yield',
];

/* 沙箱可用内置函数（RestrictedPython 6.2 safe_builtins + utility_builtins + print） */
export const SANDBOX_BUILTINS = [
  { name: 'print', doc: '打印输出，逐行捕获到 print_output（可在请求监控详情查看）' },
  { name: 'abs', doc: '绝对值' },
  { name: 'bool', doc: '布尔值转换' },
  { name: 'bytes', doc: '字节串' },
  { name: 'callable', doc: '判断对象是否可调用' },
  { name: 'chr', doc: 'ASCII 码转字符' },
  { name: 'complex', doc: '复数' },
  { name: 'delattr', doc: '删除对象属性（受沙箱写保护）' },
  { name: 'divmod', doc: '返回 (商, 余数)' },
  { name: 'float', doc: '浮点数转换' },
  { name: 'frozenset', doc: '不可变集合' },
  { name: 'hash', doc: '哈希值' },
  { name: 'hex', doc: '转十六进制字符串' },
  { name: 'id', doc: '对象标识' },
  { name: 'int', doc: '整数转换' },
  { name: 'isinstance', doc: '类型判断' },
  { name: 'issubclass', doc: '子类判断' },
  { name: 'len', doc: '长度' },
  { name: 'oct', doc: '转八进制字符串' },
  { name: 'ord', doc: '字符转 ASCII 码' },
  { name: 'pow', doc: '幂运算' },
  { name: 'range', doc: '整数序列' },
  { name: 'repr', doc: '对象字符串表示' },
  { name: 'round', doc: '四舍五入' },
  { name: 'setattr', doc: '设置对象属性（受沙箱写保护）' },
  { name: 'set', doc: '可变集合' },
  { name: 'slice', doc: '切片对象' },
  { name: 'sorted', doc: '排序返回新列表' },
  { name: 'str', doc: '字符串转换' },
  { name: 'tuple', doc: '元组转换' },
  { name: 'zip', doc: '并行迭代打包' },
];

/* 沙箱可用异常类型（safe_builtins 中的异常白名单） */
export const SANDBOX_EXCEPTIONS = [
  'ArithmeticError', 'AssertionError', 'AttributeError', 'BaseException',
  'BufferError', 'BytesWarning', 'DeprecationWarning', 'EOFError',
  'EnvironmentError', 'Exception', 'FloatingPointError', 'FutureWarning',
  'GeneratorExit', 'IOError', 'ImportError', 'ImportWarning',
  'IndentationError', 'IndexError', 'KeyError', 'KeyboardInterrupt',
  'LookupError', 'MemoryError', 'NameError', 'NotImplementedError',
  'OSError', 'OverflowError', 'PendingDeprecationWarning', 'ReferenceError',
  'RuntimeError', 'RuntimeWarning', 'StopIteration', 'SyntaxError',
  'SyntaxWarning', 'SystemError', 'SystemExit', 'TabError', 'TypeError',
  'UnboundLocalError', 'UnicodeDecodeError', 'UnicodeEncodeError',
  'UnicodeError', 'UnicodeTranslateError', 'UnicodeWarning', 'UserWarning',
  'ValueError', 'Warning', 'ZeroDivisionError',
];

/* 白名单导入模块（需在沙箱策略开启「允许导入模块」后才真正可用） */
export const SANDBOX_IMPORT_MODULES = [
  'json', 'math', 'random', 'datetime', 're', 'time', 'uuid',
  'hashlib', 'collections', 'itertools', 'functools', 'statistics', 'decimal',
];

/* 沙箱全局对象 API（与 ScriptHelp.vue 表格共用的单源数据）。
 * 成员字段：name / call(是否方法) / signature(完整写法) / type(类型) /
 * ret(返回值，方法用) / desc(说明)。 */
export const SANDBOX_API_DOCS = {
  request: {
    label: 'request 对象',
    doc: '入口函数的第一个参数，封装当前 HTTP 请求',
    members: [
      { name: 'method', signature: 'request.method', type: 'str', desc: '请求方法，如 GET / POST' },
      { name: 'path', signature: 'request.path', type: 'str', desc: '匹配到的请求路径' },
      { name: 'query_params', signature: 'request.query_params', type: 'dict', desc: 'URL 查询参数：?a=1&b=2 → {"a": "1", "b": "2"}（值为字符串）' },
      { name: 'headers', signature: 'request.headers', type: 'dict', desc: '请求头（真实 HTTP 请求的头名为小写，如 content-type）' },
      { name: 'body', signature: 'request.body', type: 'str', desc: '原始请求体文本（UTF-8 字符串），无请求体时为空字符串；JSON/XML/表单都从这里取' },
      { name: 'json', call: true, signature: 'request.json()', type: '方法', desc: '解析 JSON 请求体返回 dict；body 不是合法 JSON 时返回 {}（不报错）' },
      { name: 'client_ip', signature: 'request.client_ip', type: 'str', desc: '客户端 IP；反向代理场景取 X-Forwarded-For 第一段' },
    ],
  },
  response: {
    label: 'response 对象',
    doc: '入口函数的第二个参数，自定义状态码 / 响应头 / 响应体（dict，按键赋值）',
    members: [
      { name: 'status_code', signature: 'response["status_code"]', desc: 'HTTP 状态码（int），默认 200，如 404 / 500' },
      { name: 'headers', signature: 'response["headers"]', desc: '响应头 dict，逐个追加到最终响应，如 {"Content-Type": "application/xml; charset=utf-8"}' },
      { name: 'body', signature: 'response["body"]', desc: '响应体：dict / list 自动 JSON；字符串按内容嗅探格式（见「响应格式」）' },
    ],
  },
  soap: {
    label: 'soap 对象',
    doc: 'SOAP 解析 / 生成辅助，零配置可用；解析失败返回 ok=False 不抛异常',
    members: [
      { name: 'parse', call: true, signature: 'soap.parse(body)', ret: 'dict', desc: '解析 SOAP 请求体（含 Header/Body）；失败返回 ok=False + 中文 error，不抛异常' },
      { name: 'response', call: true, signature: 'soap.response(method, params, namespace="")', ret: 'str', desc: '生成 {method}Response 应答报文（完整 Envelope）；params 为 dict，文本自动转义' },
      { name: 'fault', call: true, signature: 'soap.fault(faultcode, faultstring, detail="")', ret: 'str', desc: '生成 SOAP 1.1 Fault 报文（完整 Envelope），文本自动转义' },
      { name: 'envelope', call: true, signature: 'soap.envelope(body_xml, soap_ns=...)', ret: 'str', desc: '把一段 XML 包进 SOAP Envelope/Body' },
    ],
  },
  parse: {
    label: 'parse 对象',
    doc: 'JSON / 表单 / 通用 XML / SOAP 统一解析，失败返回 ok=False 不抛异常',
    members: [
      { name: 'json', call: true, signature: 'parse.json(body)', ret: '{"ok", "data", "error"}', desc: '解析 JSON 请求体；data 为解析结果（dict / list / 标量）' },
      { name: 'form', call: true, signature: 'parse.form(body)', ret: '{"ok", "data", "error"}', desc: '解析表单请求体（a=1&b=2）；data 为 {字段名: 值}，同名重复字段合为 list' },
      { name: 'xml', call: true, signature: 'parse.xml(body)', ret: '{"ok", "root", "data", "error"}', desc: '解析通用 XML（非 SOAP）；root 为根元素名，data 为参数 dict' },
      { name: 'soap', call: true, signature: 'parse.soap(body)', ret: '同 soap.parse', desc: '解析 SOAP 报文，与 soap.parse(body) 完全等价' },
    ],
  },
};

/* 沙箱全局对象（词联想入口，文档引导看成员） */
const GLOBAL_OBJECTS = [
  { name: 'request', doc: '请求对象（入口函数第一个参数）：method / path / query_params / headers / body / json() / client_ip' },
  { name: 'response', doc: '响应对象（入口函数第二个参数）：response["status_code"] / ["headers"] / ["body"]' },
  { name: 'soap', doc: 'SOAP 辅助对象：soap.parse() / response() / fault() / envelope()' },
  { name: 'parse', doc: '解析辅助对象：parse.json() / form() / xml() / soap()' },
];

let registered = false;

function wordRange(model, position, wordLen) {
  return {
    startLineNumber: position.lineNumber,
    startColumn: position.column - wordLen,
    endLineNumber: position.lineNumber,
    endColumn: position.column,
  };
}

function memberItem(monaco, mem, range) {
  const K = monaco.languages.CompletionItemKind;
  const call = !!mem.call;
  return {
    label: mem.name + (call ? '()' : ''),
    kind: call ? K.Method : K.Field,
    insertText: call ? `${mem.name}($0)` : mem.name,
    insertTextRules: call
      ? monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet
      : undefined,
    detail: mem.signature + (mem.ret ? `  →  ${mem.ret}` : ''),
    documentation: mem.desc,
    sortText: '0' + mem.name,
    range,
  };
}

export function registerPythonCompletions(monaco) {
  if (registered) return;
  registered = true;
  const K = monaco.languages.CompletionItemKind;

  monaco.languages.registerCompletionItemProvider('python', {
    triggerCharacters: ['.', '['],
    provideCompletionItems(model, position) {
      const linePrefix = model.getValueInRange({
        startLineNumber: position.lineNumber,
        startColumn: 1,
        endLineNumber: position.lineNumber,
        endColumn: position.column,
      });

      // ① 成员联想：request. / soap. / parse.（response 是 dict，走 ②）
      const member = linePrefix.match(
        /([A-Za-z_][A-Za-z0-9_]*)\.\s*([A-Za-z_][A-Za-z0-9_]*)?$/
      );
      if (member && SANDBOX_API_DOCS[member[1]]) {
        const range = wordRange(model, position, (member[2] || '').length);
        return {
          suggestions: SANDBOX_API_DOCS[member[1]].members.map((mem) =>
            memberItem(monaco, mem, range)
          ),
        };
      }

      // ② response["…"] 键联想：无引号时连引号一起补上（] 交给括号自动闭合）
      const respKey = linePrefix.match(
        /response\s*\[\s*(['"]?)([A-Za-z_][A-Za-z0-9_]*)?$/
      );
      if (respKey) {
        const quote = respKey[1];
        const range = wordRange(model, position, (respKey[2] || '').length);
        return {
          suggestions: SANDBOX_API_DOCS.response.members.map((mem) => ({
            label: mem.name,
            kind: K.Field,
            insertText: quote ? mem.name : `'${mem.name}'`,
            detail: mem.signature,
            documentation: mem.desc,
            sortText: '0' + mem.name,
            range,
          })),
        };
      }

      // ③ 词联想：沙箱全局对象 / 内置 / 异常 / 白名单模块 / 关键字
      const wordInfo = model.getWordUntilPosition(position);
      const range = {
        startLineNumber: position.lineNumber,
        startColumn: wordInfo.startColumn,
        endLineNumber: position.lineNumber,
        endColumn: wordInfo.endColumn,
      };
      const item = (name, kind, doc, sortPrefix) => ({
        label: name,
        kind,
        insertText: name,
        documentation: doc,
        sortText: sortPrefix + name,
        range,
      });
      return {
        suggestions: [
          ...GLOBAL_OBJECTS.map((g) => item(g.name, K.Variable, g.doc, '0')),
          ...SANDBOX_BUILTINS.map((b) => item(b.name, K.Function, b.doc, '1')),
          ...SANDBOX_EXCEPTIONS.map((e) =>
            item(e, K.Class, '异常类型（可 try/except / raise）', '2')
          ),
          ...SANDBOX_IMPORT_MODULES.map((m) =>
            item(m, K.Module, '白名单模块（需在沙箱策略开启「允许导入模块」）', '3')
          ),
          ...PYTHON_KEYWORDS.map((k) => item(k, K.Keyword, 'Python 关键字', '4')),
        ],
      };
    },
  });
}
