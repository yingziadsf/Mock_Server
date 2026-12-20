<template>
  <div class="script-help-content">
      <!-- 模块一：快速上手 -->
      <div class="help-section">
        <h3>一、快速上手：三步写好一个脚本</h3>
        <p>
          一个脚本 = <b>入口函数 handle</b> + <b>读取请求（request）</b> + <b>定义响应（return / response）</b>。
          系统执行脚本后自动调用 <code>handle</code>，无需关心路由、序列化等细节。
        </p>
        <p><b>三步流程</b>：</p>
        <ul>
          <li><b>① 插入模板</b>：点击脚本编辑器工具栏的「插入模板」，按请求体格式选 JSON / SOAP / 通用 XML / 表单，模板自动写入编辑器；</li>
          <li><b>② 改 ★ 处</b>：模板中带 <code>★ 改这里</code> 注释的位置就是需要按业务修改的地方，其他行不用动；</li>
          <li><b>③ 点测试</b>：点右上角「测试」填写请求数据验证，通过后保存规则即可生效。</li>
        </ul>
        <p><b>最简示例</b>（返回 dict 即 JSON 响应，不需要配置响应模板）：</p>
        <div class="code-block">{{ quickExample }}</div>
        <p style="margin-top: 12px"><b>入口函数的两种形式</b>：</p>
        <n-data-table :columns="entryColumns" :data="entryData" :pagination="false" size="small" />
        <ul style="margin-top: 12px">
          <li>未定义 <code>handle</code> 入口函数的脚本会报错：「脚本格式错误：未定义入口函数」；</li>
          <li><code>return</code> 值只有 dict 才有效；返回 str / int 等会被忽略并给出警告提示。</li>
        </ul>
        <p style="margin-top: 12px"><b>完整示例：变量 + 响应模板工作流</b>（变量定义 → 脚本 → 模板 → 最终响应）：</p>
        <div class="code-block">{{ fullExample }}</div>
      </div>

      <n-divider />

      <!-- 模块二：读取请求数据 -->
      <div class="help-section">
        <h3>二、读取请求数据（request 对象）</h3>
        <p>
          <code>request</code> 是内建的请求上下文对象，<b>属性访问和下标访问都可以</b>：
          <code>request.body</code> 与 <code>request["body"]</code> 等价。
        </p>
        <n-data-table :columns="requestColumns" :data="requestData" :pagination="false" size="small" />
        <p style="margin-top: 12px"><b>注意事项</b>：</p>
        <ul>
          <li><code>request</code> 是对象不是字符串：把它传给 <code>unquote(request)</code> 等字符串函数会报错并给出指引，字符串处理请传 <code>request.body</code>；</li>
          <li>JSON 请求体：用 <code>request.json()</code> 或 <code>parse.json(request.body)</code>（后者解析失败会给出原因，见下文解析辅助）；</li>
          <li>XML / SOAP / 表单等其他格式：都是从 <code>request.body</code> 字符串出发，用 <code>parse</code> / <code>soap</code> 解析辅助处理（见下文）。</li>
        </ul>
      </div>

      <n-divider />

      <!-- 模块三：解析辅助（parse / soap） -->
      <div class="help-section">
        <h3>三、解析请求体：parse 与 soap 解析辅助</h3>
        <n-alert type="info" :show-icon="true">
          脚本沙箱内建 <code>parse</code> 和 <code>soap</code> 两个全局对象（宿主实现的解析辅助），
          <b>默认沙箱策略即可用，无需开启「允许导入模块」</b>，覆盖 JSON / 表单 / 通用 XML / SOAP 全部常见格式。
          所有解析方法<b>失败都不抛异常</b>，统一返回 <code>ok=False</code> + 中文 <code>error</code>，可据此返回错误响应。
          规则编辑器「插入模板」按格式选对应模板即可直接使用。
        </n-alert>
        <p style="margin-top: 12px"><b>parse 对象（JSON / 表单 / 通用 XML / SOAP）</b>：</p>
        <n-data-table :columns="parseColumns" :data="parseData" :pagination="false" size="small" />
        <p style="margin-top: 12px"><b>soap 对象（SOAP 报文解析与构造）</b>：</p>
        <n-data-table :columns="soapColumns" :data="soapData" :pagination="false" size="small" />

        <h4 style="margin: 20px 0 8px">解析返回结构详解</h4>
        <ul>
          <li><b>通用约定</b>：返回 dict，含 <code>ok</code>（是否成功）与 <code>error</code>（失败原因，中文，成功时为 None）；</li>
          <li><b>parse.json(body)</b>：<code>data</code> = JSON 解析结果（dict / list / 标量，通常为 dict）；</li>
          <li><b>parse.form(body)</b>：<code>data</code> = {字段名: 值} dict（<code>a=1&amp;b=2</code> 形式）；同名重复字段合为 list；</li>
          <li><b>parse.xml(body)</b>：<code>root</code> = 根元素名（去命名空间前缀），<code>data</code> = 根元素的参数 dict；</li>
          <li><b>soap.parse(body)</b>（等价 parse.soap）：<code>method</code> = Body 下第一个子元素的本地名（接口方法名，如 getUser）；
            <code>namespace</code> = 方法元素的命名空间 URI；<code>params</code> = Body 参数 dict；
            <code>header</code> = <code>&lt;soap:Header&gt;</code> 下第一个元素的参数 dict（无 Header 或 Header 为空时为 <code>{}</code>）；
            识别 SOAP 1.1 / 1.2，非法 XML、非 SOAP 报文返回 <code>ok=False</code>。</li>
        </ul>
        <p style="margin-top: 12px"><b>参数 dict 的值结构约定</b>（parse.xml 的 data 与 soap.parse 的 params / header 共用）：</p>
        <n-data-table :columns="paramColumns" :data="paramData" :pagination="false" size="small" />

        <h4 style="margin: 20px 0 8px">soap 构造应答（response / fault / envelope）</h4>
        <ul>
          <li><code>soap.response(method, params, namespace)</code> 生成 <code>{method}Response</code> 完整 Envelope；
            params 的写法与解析结果对称：标量→元素文本、dict→嵌套元素、list→同名重复元素，文本自动转义（防注入）；</li>
          <li><code>soap.fault(faultcode, faultstring, detail)</code> 生成标准 SOAP 1.1 Fault 报文；</li>
          <li><code>soap.envelope(body_xml)</code> 把任意一段 XML 包进 SOAP Envelope/Body。</li>
        </ul>

        <h4 style="margin: 20px 0 8px">各格式脚本模板（「插入模板」的完整内容）</h4>
        <p>以下模板即编辑器工具栏「插入模板」写入的内容，<code>★ 改这里</code> 处按业务修改即可直接使用：</p>

        <h5 class="tpl-title">JSON 请求（模板：JSON 请求）</h5>
        <div class="code-block">{{ tpl('json') }}</div>

        <h5 class="tpl-title">SOAP 请求（模板：SOAP 请求，含 Header 提取与 Fault 应答）</h5>
        <div class="code-block">{{ tpl('soap') }}</div>

        <h5 class="tpl-title">通用 XML 请求（模板：通用 XML 请求，非 SOAP）</h5>
        <div class="code-block">{{ tpl('xml') }}</div>

        <h5 class="tpl-title">表单请求（模板：表单请求，a=1&amp;b=2 形式）</h5>
        <div class="code-block">{{ tpl('form') }}</div>
      </div>

      <n-divider />

      <!-- 模块四：返回响应 -->
      <div class="help-section">
        <h3>四、返回响应（return / response / 响应模板）</h3>
        <p><b>响应体的生成规则</b>（按以下优先级取第一个命中的）：</p>
        <n-data-table :columns="respRuleColumns" :data="respRuleData" :pagination="false" size="small" />
        <p style="margin-top: 12px"><b>response 字段</b>（用 <code>def handle(request, response)</code> 时可用）：</p>
        <n-data-table :columns="respColumns" :data="respData" :pagination="false" size="small" />
        <ul style="margin-top: 12px">
          <li>脚本里设置 <code>response["headers"]["Content-Type"]</code> 会覆盖「响应格式」选项的值（特殊场景才需要，一般不用）；</li>
          <li>状态码 / 响应头在两种入口函数形式下都会生效（<code>response</code> 在 <code>handle(request)</code> 形式下不可见，需要时改用两参数形式）。</li>
        </ul>

        <h4 style="margin: 20px 0 8px">响应模板与变量（${变量名} 替换）</h4>
        <p>在规则编辑页「响应变量」区域声明变量，脚本 <code>return</code> 的 dict 中同名 key 的值替换进模板：</p>
        <n-data-table :columns="varDefColumns" :data="varDefData" :pagination="false" size="small" />
        <p style="margin-top: 12px"><b>替换规则</b>：</p>
        <ul>
          <li>脚本返回 dict 中缺少某 key → 该变量替换为空字符串 <code>""</code>；</li>
          <li>模板引用了未定义的变量 → 占位符原样保留；</li>
          <li>非变量部分的静态文本原样保留。</li>
        </ul>
        <p style="margin-top: 12px"><b>变量类型映射</b>：</p>
        <n-data-table :columns="typeMapColumns" :data="typeMapData" :pagination="false" size="small" />
        <p style="margin-top: 12px">
          上文模块一的「完整示例」演示了变量工作流的全过程（变量定义 → 脚本 return → 模板 ${变量名} → 最终响应）。
        </p>

        <h4 style="margin: 20px 0 8px">响应格式（Content-Type）</h4>
        <p>每条规则可选择响应格式，系统自动设置正确的 <code>Content-Type</code> 响应头：</p>
        <n-data-table :columns="formatColumns" :data="formatData" :pagination="false" size="small" />
        <p style="margin-top: 12px"><b>「自动」模式的判断规则</b>：</p>
        <ul>
          <li>dict / list → JSON（application/json）；</li>
          <li>字符串以 <code>{</code> / <code>[</code> 开头且是合法 JSON → JSON；<code>&lt;</code> 开头 → XML / HTML（按内容区分）；<code>var </code> / <code>function</code> 等开头 → JavaScript；多行等宽逗号 → CSV；</li>
          <li>其他 → text/plain。</li>
        </ul>
        <p style="margin-top: 12px"><b>提示</b>：静态规则（STATIC）直接填写对应格式的文本即可；脚本规则（SCRIPT）的格式化响应见上文 response["body"] 说明。</p>

        <h4 style="margin: 20px 0 8px">完整示例：JSON（最常用）</h4>
        <div class="code-block">{{ examples.json }}</div>

        <h4 style="margin: 20px 0 8px">完整示例：XML</h4>
        <div class="code-block">{{ examples.xml }}</div>

        <h4 style="margin: 20px 0 8px">完整示例：HTML</h4>
        <div class="code-block">{{ examples.html }}</div>

        <h4 style="margin: 20px 0 8px">完整示例：JavaScript</h4>
        <div class="code-block">{{ examples.javascript }}</div>

        <h4 style="margin: 20px 0 8px">完整示例：CSV（含表头 + 下载）</h4>
        <div class="code-block">{{ examples.csv }}</div>

        <h4 style="margin: 20px 0 8px">完整示例：纯文本</h4>
        <div class="code-block">{{ examples.text }}</div>
      </div>

      <n-divider />

      <!-- 模块五：安全策略配置说明 -->
      <div class="help-section">
        <h3>五、安全策略配置说明</h3>
        <n-data-table :columns="sandboxColumns" :data="sandboxData" :pagination="false" size="small" />
        <p style="margin-top: 12px"><b>超时时间</b>：每条规则独立设置，范围 1~60 秒，默认 5 秒。</p>
        <p><b>print 调试</b>：脚本中可直接使用 <code>print(...)</code>，输出会被逐行捕获，展示在两处：规则编辑页「测试」结果面板，以及「请求监控 → 请求详情 → 脚本 print 输出」。排查脚本问题优先用 print，不要依赖抛异常。</p>
        <n-alert type="warning" :show-icon="true">
          安全建议：生产环境建议保持默认策略（大部分权限关闭），仅在测试需要时逐项开启。内存监控与线程隔离建议始终保持开启。
          parse / soap 解析辅助是内建对象，不受导入白名单限制，默认策略即可用。
        </n-alert>
      </div>

      <n-divider />

      <!-- 模块六：测试功能使用说明 -->
      <div class="help-section">
        <h3>六、测试功能使用说明</h3>
        <p><b>页面测试入口</b>：规则编辑页右上角的「测试」按钮。</p>
        <p><b>请求数据填写说明</b>：</p>
        <ul>
          <li>method 和 path 自动填充规则配置值，可手动修改；</li>
          <li>query_params、headers 为 JSON 格式，可选填写；</li>
          <li><b>body 为必填项</b>，未填写时点击测试会提示：「测试失败：未提供请求体（body），请在测试区域填写请求数据后再试。」</li>
        </ul>
        <p><b>测试结果展示</b>：脚本输出、最终响应体、print 输出、执行耗时、错误信息。</p>
        <n-alert type="info" :show-icon="true">
          测试注意事项：测试不影响已保存的规则，仅在内存中执行，不会持久化。
        </n-alert>

        <h4 style="margin: 20px 0 8px">脚本测试接口（自动化 / 脚本调试用）</h4>
        <p><code>POST /mock/mock_server/api/scripts/test</code>（管理 API，需登录令牌；页面「测试」按钮调用的就是它）。</p>
        <p><b>请求 Body 字段</b>：</p>
        <n-data-table :columns="apiReqColumns" :data="apiReqData" :pagination="false" size="small" />
        <p style="margin-top: 12px"><b>返回字段</b>：</p>
        <n-data-table :columns="apiRespColumns" :data="apiRespData" :pagination="false" size="small" />
        <p style="margin-top: 12px"><b>说明</b>：传 <code>rule_id</code> 时优先使用该规则已保存的脚本 / 沙箱 / 模板配置；
          <code>response_body</code> 的生成逻辑与线上请求一致（响应模板 &gt; return dict &gt; response["body"]）。</p>
      </div>
  </div>
</template>

<script setup>
import { SCRIPT_TEMPLATES } from './rule/scriptTemplates';
import { SANDBOX_API_DOCS } from '@/editor/pythonCompletions';

/* 「插入模板」各格式模板（与编辑器下拉同源，单源常量） */
const tpl = (key) => (SCRIPT_TEMPLATES.find((t) => t.key === key) || {}).code || '';

const quickExample = `def handle(request):
    data = request.json()              # 读取 JSON 请求体
    return {"hello": data.get("name", "world")}

# 返回的 dict 直接变成 JSON 响应：
# {"hello": "world"}`;

const entryColumns = [
  { title: '入口函数', key: 'fn', render: (row) => row.fn },
  { title: '适用场景', key: 'use', render: (row) => row.use },
  { title: '响应怎么定', key: 'resp', render: (row) => row.resp },
];
const entryData = [
  {
    fn: 'def handle(request):',
    use: '只读取请求、返回数据（最简单，推荐）',
    resp: 'return {...}：没配响应模板时 dict 直接作为 JSON 响应；配了模板时作为 ${变量名} 的替换值',
  },
  {
    fn: 'def handle(request, response):',
    use: '需要自定义状态码 / 响应头 / 响应体',
    resp: '通过 response["status_code"] / response["headers"] / response["body"] 设置；return {...} 行为同上',
  },
];

const requestColumns = [
  { title: '写法', key: 'usage', render: (row) => row.usage },
  { title: '类型', key: 'type', render: (row) => row.type },
  { title: '说明', key: 'desc', render: (row) => row.desc },
];
/* request / parse / soap / response 的 API 说明与编辑器输入联想共用单源数据
 * （@/editor/pythonCompletions 的 SANDBOX_API_DOCS），改一处两边同步 */
const requestData = SANDBOX_API_DOCS.request.members.map((m) => ({
  usage: m.signature, type: m.type, desc: m.desc,
}));

const parseColumns = [
  { title: 'API', key: 'api', render: (row) => row.api },
  { title: '返回', key: 'ret', render: (row) => row.ret },
  { title: '说明', key: 'desc', render: (row) => row.desc },
];
const parseData = SANDBOX_API_DOCS.parse.members.map((m) => ({
  api: m.signature, ret: m.ret, desc: m.desc,
}));

const soapColumns = [
  { title: 'API', key: 'api', render: (row) => row.api },
  { title: '返回', key: 'ret', render: (row) => row.ret },
  { title: '说明', key: 'desc', render: (row) => row.desc },
];
const soapData = SANDBOX_API_DOCS.soap.members.map((m) => ({
  api: m.signature, ret: m.ret, desc: m.desc,
}));

const paramColumns = [
  { title: 'XML 写法', key: 'xml', render: (row) => row.xml },
  { title: '解析结果', key: 'val', render: (row) => row.val },
];
const paramData = [
  { xml: '<name>张三</name>', val: '{"name": "张三"}（纯文本元素 → 字符串值）' },
  { xml: '<user><id>1</id></user>', val: '{"user": {"id": "1"}}（有子元素 → 嵌套 dict）' },
  { xml: '<a>文本<b>x</b></a>', val: '{"a": {"#text": "文本", "b": "x"}}（既有文本又有子元素 → 文本存 "#text" 键）' },
  { xml: '<tag>1</tag><tag>2</tag>', val: '{"tag": ["1", "2"]}（同名重复元素 → list）' },
  { xml: '<ns:name>x</ns:name>', val: '{"name": "x"}（命名空间前缀自动去掉）' },
];

const respRuleColumns = [
  { title: '优先级', key: 'pri', render: (row) => row.pri },
  { title: '脚本写法', key: 'how', render: (row) => row.how },
  { title: '最终响应体', key: 'out', render: (row) => row.out },
];
const respRuleData = [
  { pri: '1（最高）', how: 'return {...} 且规则配置了「响应模板」', out: '模板中 ${变量名} 替换后的文本（此时 response["body"] 被忽略）' },
  { pri: '2', how: '脚本设置了 response["body"]', out: 'body 内容：dict / list 自动序列化为 JSON；字符串按内容自动嗅探格式' },
  { pri: '3', how: 'return {...} 且未配置响应模板、未设置 response["body"]', out: 'dict 直接序列化为 JSON（最简单用法）' },
];

const respColumns = [
  { title: '字段', key: 'field', render: (row) => row.field },
  { title: '说明', key: 'desc', render: (row) => row.desc },
];
const respData = SANDBOX_API_DOCS.response.members.map((m) => ({
  field: m.signature, desc: m.desc,
}));

const varDefColumns = [
  { title: '变量属性', key: 'attr', render: (row) => row.attr },
  { title: '说明', key: 'desc', render: (row) => row.desc },
];
const varDefData = [
  { attr: '变量名（key）', desc: '脚本返回 dict 中对应的 key，如 user_name、order_id' },
  { attr: '显示名（alias）', desc: '可选的友好名称，用于前端展示' },
  { attr: '变量类型', desc: 'string / number / boolean / object / array' },
];

const typeMapColumns = [
  { title: '变量类型', key: 'vtype', render: (row) => row.vtype },
  { title: 'Python 类型', key: 'ptype', render: (row) => row.ptype },
  { title: '模板替换结果示例', key: 'example', render: (row) => row.example },
];
const typeMapData = [
  { vtype: 'string', ptype: 'str', example: '"张三"' },
  { vtype: 'number', ptype: 'int / float', example: '42' },
  { vtype: 'boolean', ptype: 'bool', example: 'true / false' },
  { vtype: 'object', ptype: 'dict', example: '{"a": 1}' },
  { vtype: 'array', ptype: 'list', example: '[1, 2]' },
];

const fullExample = `# 1. 变量定义（规则编辑页「响应变量」区域）：
#    user_name(string) / user_role(string) / order_count(number) / is_active(boolean)

# 2. 脚本编写（return 的 dict 的 key 与变量名一致）：
def handle(request):
    user_id = request.json().get("user_id")
    return {
        "user_name": "张三" if user_id == 1 else "普通用户",
        "user_role": "admin" if user_id == 1 else "guest",
        "order_count": 42 if user_id == 1 else 0,
        "is_active": True,
    }

# 3. 响应模板：
{
  "code": 200,
  "data": {
    "user_name": "\${user_name}",
    "user_role": "\${user_role}",
    "order_count": \${order_count},
    "is_active": \${is_active}
  }
}

# 4. 最终响应（user_id=1 时）：
{
  "code": 200,
  "data": {
    "user_name": "张三",
    "user_role": "admin",
    "order_count": 42,
    "is_active": true
  }
}`;

const formatColumns = [
  { title: '格式', key: 'fmt', render: (row) => row.fmt },
  { title: 'Content-Type', key: 'ct', render: (row) => row.ct },
  { title: '适用场景', key: 'use', render: (row) => row.use },
];
const formatData = [
  { fmt: '自动', ct: '系统自动判断', use: '默认推荐，根据内容智能设置' },
  { fmt: 'JSON', ct: 'application/json; charset=utf-8', use: 'REST API 标准响应' },
  { fmt: 'XML', ct: 'application/xml; charset=utf-8', use: 'SOAP / 旧系统 / Java 微服务对接' },
  { fmt: 'HTML', ct: 'text/html; charset=utf-8', use: '网页片段 / 嵌入前端页面' },
  { fmt: 'JavaScript', ct: 'application/javascript; charset=utf-8', use: 'JSONP 回调 / JS 配置文件' },
  { fmt: '纯文本', ct: 'text/plain; charset=utf-8', use: '日志行 / 纯文本协议' },
  { fmt: 'CSV', ct: 'text/csv; charset=utf-8', use: 'Excel 导入导出（建议加 Content-Disposition 触发下载）' },
];

const examples = {
  json:
`# 规则配置：响应格式 → JSON
# 脚本（最简写法：return dict 即 JSON；也可以用静态规则直接填 JSON 文本）：
def handle(request):
    uid = request.json().get("user_id", 0)
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "id": uid,
            "name": "张三" if uid == 1 else "用户" + str(uid),
            "active": True,
        }
    }

# 最终响应（Content-Type: application/json; charset=utf-8）：
# {"code":0,"message":"ok","data":{"id":1,"name":"张三","active":true}}`,

  xml:
`# 规则配置：响应格式 → XML
def handle(request, response):
    uid = request.json().get("user_id", 0)
    response["status_code"] = 200
    response["body"] = (
        '<?xml version="1.0" encoding="UTF-8"?>\\n'
        '<user>\\n'
        f'    <id>{uid}</id>\\n'
        f'    <name>{"张三" if uid == 1 else "普通用户"}</name>\\n'
        '    <active>true</active>\\n'
        '</user>'
    )
    return {}

# 最终响应（Content-Type: application/xml; charset=utf-8）：
# <?xml version="1.0" encoding="UTF-8"?>
# <user>
#     <id>1</id>
#     <name>张三</name>
#     <active>true</active>
# </user>`,

  html:
`# 规则配置：响应格式 → HTML
def handle(request, response):
    name = request.query_params.get("name", "访客")
    response["status_code"] = 200
    response["body"] = f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"><title>Mock 页面</title></head>
<body>
  <h1>你好，{name}！</h1>
  <p>这是一段由 Mock 桩返回的 HTML。</p>
</body>
</html>"""
    return {}

# 最终响应（Content-Type: text/html; charset=utf-8）：浏览器直接渲染为页面。`,

  javascript:
`# 规则配置：响应格式 → JavaScript
# 常用于 JSONP 接口、动态 JS 配置等。
def handle(request, response):
    cb = request.query_params.get("callback", "handleResponse")
    response["status_code"] = 200
    response["body"] = (
        f'{cb}('
        '{"status": "ok", "version": "1.0.0", "features": ["a", "b"]}'
        ');'
    )
    return {}

# 最终响应（Content-Type: application/javascript; charset=utf-8）：
# handleResponse({"status": "ok", "version": "1.0.0", "features": ["a", "b"]});`,

  csv:
`# 规则配置：响应格式 → CSV
# 建议搭配 Content-Disposition 触发浏览器下载。
def handle(request, response):
    response["status_code"] = 200
    response["headers"]["Content-Disposition"] = "attachment; filename=users.csv"
    response["body"] = (
        "id,name,email,created_at\\n"
        "1,张三,zhangsan@example.com,2025-01-15\\n"
        "2,李四,lisi@example.com,2025-03-20\\n"
        "3,王五,wangwu@example.com,2025-06-08"
    )
    return {}

# 最终响应（Content-Type: text/csv; charset=utf-8）：
# 浏览器触发下载，文件名 users.csv。`,

  text:
`# 规则配置：响应格式 → 纯文本
def handle(request, response):
    response["status_code"] = 200
    response["body"] = "pong"
    return {}

# 最终响应（Content-Type: text/plain; charset=utf-8）：
# pong`,
};

const sandboxColumns = [
  { title: '策略项', key: 'name', render: (row) => row.name },
  { title: '默认值', key: 'def', render: (row) => row.def },
  { title: '作用与影响', key: 'desc', render: (row) => row.desc },
];
const sandboxData = [
  { name: '允许导入模块（allow_import）', def: '默认禁止', desc: '开启后按导入模式控制范围，见下一行 import_mode' },
  { name: '导入模式（import_mode）', def: '白名单', desc: '白名单：仅允许安全白名单模块（json/math/random/datetime 等，悬停白名单选项后的问号可查看完整分类列表）；Python 标准库：允许常用安全标准库（subprocess/ctypes 等系统交互模块始终禁止）；自定义：白名单模块 + 常用安全标准库 + 已选中的第三方包（上传包与系统已安装包，.whl / .py 上传后以标签展示，可随时删除）。脚本运行时按「导入名」校验：from X import Y 校验的是 X，与所选包的顶层模块名比对（发行名与导入名不一致属正常，如 python-dateutil 提供 dateutil、PyYAML 提供 yaml），越界导入将报错' },
  { name: '禁止文件系统操作（allow_filesystem）', def: '默认禁止', desc: '开启后必须填写「操作目录」：脚本仅能读写该目录内的文件（open / os / shutil / pathlib），访问其他目录将被拒绝并抛出 PermissionError' },
  { name: '禁止网络请求（allow_network）', def: '默认禁止', desc: '关闭时 urllib、socket、http 等不可用' },
  { name: '禁止黑名单函数（allow_blacklist_functions）', def: '默认禁止', desc: '关闭时 eval、exec、compile、globals、locals、input 等不可用' },
  { name: '执行超时（timeout）', def: '5 秒', desc: '脚本执行超过设定秒数强制终止，每条规则可独立设置（1~60 秒）' },
  { name: '内存限制（allow_memory_monitor）', def: '开启', desc: '监控脚本内存使用，防止 OOM，建议保持开启' },
  { name: '执行线程隔离（allow_thread_isolation）', def: '开启', desc: '脚本在独立线程中执行，避免阻塞主线程，不建议关闭' },
];

const apiReqColumns = [
  { title: '字段', key: 'field', render: (row) => row.field },
  { title: '必填', key: 'req', render: (row) => row.req },
  { title: '说明', key: 'desc', render: (row) => row.desc },
];
const apiReqData = [
  { field: 'body', req: '必填', desc: '模拟请求体文本；不填直接返回「测试失败：未提供请求体（body）…」' },
  { field: 'script_content', req: '必填*', desc: '脚本内容；传 rule_id 时可省略（用规则里已保存的脚本）' },
  { field: 'method / path', req: '可选', desc: '模拟请求方法与路径，默认 POST /api/test；传 rule_id 时用规则配置' },
  { field: 'query_params / headers', req: '可选', desc: '模拟查询参数 / 请求头，JSON 对象' },
  { field: 'sandbox_config / script_timeout', req: '可选', desc: '沙箱策略 / 超时秒数；传 rule_id 时用规则配置' },
  { field: 'response_variables / response_template', req: '可选', desc: '响应变量列表 / 响应模板；传 rule_id 时用规则配置' },
];

const apiRespColumns = [
  { title: '字段', key: 'field', render: (row) => row.field },
  { title: '说明', key: 'desc', render: (row) => row.desc },
];
const apiRespData = [
  { field: 'success', desc: '是否执行成功（注意：HTTP 状态恒为 200，失败信息看 error）' },
  { field: 'script_output', desc: '脚本 return 的变量 dict' },
  { field: 'print_output', desc: 'print(...) 捕获的逐行输出（字符串数组）' },
  { field: 'response_body', desc: '最终响应体文本（生成规则与线上请求一致）' },
  { field: 'execution_time_ms', desc: '脚本执行耗时（毫秒）' },
  { field: 'error / warning', desc: '错误信息（失败时）/ 警告提示（如 return 类型不对）' },
];
</script>

<style scoped>
.script-help-content p {
  margin: 0 0 var(--sp-2);
  color: var(--text-body);
}
.tpl-title {
  margin: 16px 0 6px;
  font-size: 13px;
  color: var(--text-body);
}
</style>
