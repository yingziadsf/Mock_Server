/* S24: RuleEdit 共享状态 composable —— form / sandbox / chaos / 查重 / 变量表 / 测试面板。
 * 由 RuleEdit.vue 调用一次并 provide('ruleForm')，子组件 inject 获取。
 * 纯重构，不改任何业务逻辑。 */
import { ref, reactive, computed, watch, onBeforeUnmount, h } from 'vue';
import { useRoute } from 'vue-router';
import { NInput, NSelect, NButton, NSwitch } from 'naive-ui';
import { message } from '@/utils/naive-discrete';
import { rulesApi, scriptsApi } from '@/api';
import { usePermission } from '@/utils/permission';
import { PermTip } from '@/components/PermTip';
import { DEFAULT_SCRIPT_TEMPLATE } from './scriptTemplates';
import { useViewport } from '@/composables/useViewport';

export function useRuleForm() {
  const route = useRoute();
  const isEdit = computed(() => !!route.params.id);
  const { has: hasPerm, tip: permTip } = usePermission();

  /* ── 页头 / 抽屉 / 弹窗 UI 状态 ──────────────────────────────────── */
  const helpVisible = ref(false);

/* S4-A：沙箱高危能力门 —— 非白名单导入/文件系统/网络/动态执行需 rule:update 或 system:manage */
const HIGH_RISK_KEYS = ['allow_filesystem', 'allow_network', 'allow_blacklist_functions'];
const canHighRisk = computed(() => hasPerm(['rule:update', 'system:manage']));
const highRiskTip = permTip(['rule:update', 'system:manage']);

const methods = ['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'ALL'];
const methodOptions = methods.map((m) => ({ label: m, value: m }));
const varTypes = ['string', 'number', 'boolean', 'object', 'array'];
const varTypeOptions = varTypes.map((t) => ({ label: t, value: t }));

const formatOptions = [
  { label: '自动（推荐）', value: 'auto' },
  { label: 'JSON', value: 'json' },
  { label: 'XML', value: 'xml' },
  { label: 'HTML', value: 'html' },
  { label: 'JavaScript', value: 'javascript' },
  { label: '纯文本', value: 'text' },
  { label: 'CSV', value: 'csv' },
];

/* 第三十一批：此前本文件自维护 window.innerWidth + resize，断点 640/1000
   与 useViewport 的三档（767/1023）不一致；且 resize 注册写在 RuleEdit.vue、
   移除写在本文件，形成跨文件耦合。统一改用单例 matchMedia。 */
const { isMobile, isTablet } = useViewport();

/* ─────────────── 方案 C：页头摘要与高级设置抽屉 ─────────────── */
const advVisible = ref(false);

/* 抽屉宽度（第三十一批）：手机档全屏、平板档 94vw、桌面档 2/3 屏。
   高级设置抽屉与脚本说明抽屉共用同一口径，避免两处各写一份。 */
const drawerWidth = computed(() =>
  isMobile.value ? '100%' : (isTablet.value ? '94vw' : '66.67%')
);

/* 白名单模块分类：后端 /scripts/sandbox-info 唯一源头，驱动问号提示 */
const whitelistCategories = ref([]);

/* 文件系统操作目录必填校验状态 */
const fsDirError = ref(false);
function validateFsDir() {
  fsDirError.value = sandbox.allow_filesystem
    && !(sandbox.fs_allowed_dir && sandbox.fs_allowed_dir.trim());
  return !fsDirError.value;
}

/** 页头副标题：方法 + 路径 + 响应模式 + 格式，一眼确认正在编辑的接口 */
const FORMAT_LABEL = { auto: '自动', json: 'JSON', xml: 'XML', html: 'HTML', javascript: 'JS', text: '纯文本', csv: 'CSV' };
const headerSub = computed(
  () => {
    const mode = form.response_type === 'SCRIPT' ? '脚本响应' : '静态响应';
    const fmt = FORMAT_LABEL[form.response_format] || form.response_format;
    return `${form.method} ${form.path || '/'} · ${mode} · ${fmt}`;
  }
);

// 响应格式 → Monaco language id（Monaco 内建 json/xml/html/javascript 高亮，
// 其他格式用 plaintext；auto 不确定什么格式也用 plaintext 避免误导）
const FORMAT_EDITOR_LANG = {
  auto: 'plaintext', json: 'json', xml: 'xml', html: 'html',
  javascript: 'javascript', text: 'plaintext', csv: 'plaintext',
};
const formatLabel = computed(() => FORMAT_LABEL[form.response_format] || form.response_format);
const staticEditorLanguage = computed(() => FORMAT_EDITOR_LANG[form.response_format] || 'json');
const templateEditorLanguage = computed(() => FORMAT_EDITOR_LANG[form.response_format] || 'json');
const CT_MAP = {
  json: 'application/json; charset=utf-8',
  xml: 'application/xml; charset=utf-8',
  html: 'text/html; charset=utf-8',
  javascript: 'application/javascript; charset=utf-8',
  text: 'text/plain; charset=utf-8',
  csv: 'text/csv; charset=utf-8',
};
/* 提示语（第三十九批）：短版一行内放得下，直接常显；长版经悬停 title / 点击展开
   展示（见 EditorPane 的 .editor-pane__hint）。 */
const formatHint = computed(() => {
  const f = form.response_format;
  if (!f || f === 'auto') return '原样返回；{ 或 [ 开头识别为 JSON，其余 text/plain';
  return `强制 Content-Type：${CT_MAP[f]}`;
});
const formatHintFull = computed(() => {
  const f = form.response_format;
  if (!f || f === 'auto') {
    return '响应内容原样返回；系统根据内容自动判断 Content-Type（以 { / [ 开头识别为 JSON，其他为 text/plain）';
  }
  return `Content-Type 将被强制设置为 ${CT_MAP[f]}。格式切换后请重新检查下方编辑器里的内容是否匹配。`;
});

/** 故障注入启用计数：驱动入口条徽标（0 项 = 未启用灰色态） */
const chaosEnabledCount = computed(
  () => [chaos.delay, chaos.timeout, chaos.error, chaos.disconnect].filter((c) => c.enabled).length
);
const advBadgeText = computed(() =>
  chaosEnabledCount.value > 0 ? `故障注入 ${chaosEnabledCount.value} 项启用` : '故障注入未启用'
);

const form = reactive({
  name: '',
  path: '',
  method: 'GET',
  response_type: 'STATIC',
  response_format: 'auto',
  static_body: '{\n  "code": 200,\n  "message": "success"\n}',
  script_content: DEFAULT_SCRIPT_TEMPLATE,
  script_timeout: 5,
  response_variables: [],
  response_template: '',
  // 接口详情（第五十五批）：请求参数 / 响应参数 / 响应示例。
  // 纯文档元数据，静态/脚本模式都可填；参数行带内部 _uid 作 row-key。
  // description 仅随规则透传保存（UI 已按需求移除「接口说明」分区，存量不丢）。
  api_detail: {
    description: '',
    request_params: [],
    response_params: [],
    response_example: '',
  },
  is_active: true,
});

const sandbox = reactive({
  allow_import: false,
  import_mode: 'whitelist',
  custom_packages: [],
  allow_filesystem: false,
  fs_allowed_dir: '',
  allow_network: false,
  allow_blacklist_functions: false,
  allow_memory_monitor: true,
  allow_thread_isolation: true,
});

/* 导入模式说明文案：随选中模式切换 */
const importModeHint = computed(() => {
  switch (sandbox.import_mode) {
    case 'stdlib':
      return '允许常用安全标准库；subprocess / ctypes 等系统交互模块始终禁止，文件与网络模块另需对应开关。';
    case 'custom':
      return '白名单模块 + 常用安全标准库 + 已选中的第三方包（上传包与系统已安装包）；包在「系统设置 → 第三方包仓库」上传维护。';
    default:
      return '仅允许安全白名单模块（悬停问号查看完整列表）；文件与网络模块另需对应开关。';
  }
});

/* 点击沙箱卡片头部（复选框以外区域）切换启用态；与混沌卡片同一交互 */
function toggleSandboxHead(event, key) {
  if (event.target.closest('.n-checkbox') || event.target.closest('.perm-disabled-wrap')) return;
  // S4-A：高危能力开关无权限时不可通过点击卡片头部绕过
  if (HIGH_RISK_KEYS.includes(key) && !canHighRisk.value) return;
  sandbox[key] = !sandbox[key];
}

/* ── 自定义第三方包：搜索选择（数据源 = 系统设置页的包仓库） ──
   上传/删除已移至系统设置页；此处仅选择，选中时做依赖提示。 */
const packages = ref([]);
const pkgsLoading = ref(false);

const pkgOptions = computed(() =>
  packages.value.map((p) => ({
    label: p.version ? `${p.name}（${p.version}）` : p.name,
    value: p.filename,
    modules: p.modules || [],
  }))
);

/* 搜索过滤：匹配包名或展示名，同时命中顶层模块名 */
function pkgSelectFilter(pattern, option) {
  const p = String(pattern || '').trim().toLowerCase();
  if (!p) return true;
  const hay = `${option.label} ${(option.modules || []).join(' ')}`.toLowerCase();
  return hay.includes(p);
}

/* 上一次选中集合：diff 出本次新增项做依赖提示 */
let lastPkgSelection = [];

const normName = (n) => (n || '').trim().toLowerCase().replace(/[-_.]+/g, '-');

function pkgFileForDepName(depName) {
  const target = normName(depName);
  return packages.value.find((p) => normName(p.name) === target)?.filename;
}

/** 选中包时的依赖检查（与系统设置页口径一致：可选依赖不校验，只看必须依赖）：
 *  - 必须依赖未上传 → 提示先到系统设置页上传；
 *  - 必须依赖已上传但未选中 → 提示需同时选中对应依赖包。 */
function onPkgSelect(value) {
  const selected = value || [];
  const added = selected.filter((v) => !lastPkgSelection.includes(v));
  lastPkgSelection = [...selected];
  for (const fn of added) {
    const pkg = packages.value.find((p) => p.filename === fn);
    if (!pkg || !Array.isArray(pkg.dependencies) || pkg.dependencies.length === 0) continue;
    // 可选依赖（extra 类 marker）仅展示不强制，必须依赖缺失才提示
    const required = pkg.dependencies.filter((d) => !d.optional);
    if (required.length === 0) continue;
    const notUploaded = required.filter((d) => !d.present).map((d) => d.name);
    if (notUploaded.length) {
      message.warning(
        `「${pkg.name}」依赖 ${notUploaded.join('、')}，该依赖尚未在系统设置页面上传，请先上传后再选择`);
      continue; // 依赖都未上传，「同时选中」的提示无意义
    }
    const depFiles = [...new Set(
      required.map((d) => pkgFileForDepName(d.name)).filter(Boolean)
    )];
    const notSelected = depFiles.filter((f) => !selected.includes(f));
    if (notSelected.length) {
      const names = notSelected.map((f) => packages.value.find((p) => p.filename === f)?.name || f);
      message.warning(`「${pkg.name}」依赖 ${names.join('、')}，请同时选中这些依赖包`);
    }
  }
}

const chaos = reactive({
  delay: { enabled: false, delay_type: null, delay_ms: 1000, min_ms: 100, max_ms: 5000, percent: 50 },
  timeout: { enabled: false, timeout_type: null, timeout_ms: 5000 },
  error: { enabled: false, error_type: null, status_code: 500, body: '' },
  disconnect: { enabled: false },
});

// 勾选「启用」时才为类型赋默认值，未启用时类型保持未选择
watch(() => chaos.delay.enabled, (v) => { if (v && !chaos.delay.delay_type) chaos.delay.delay_type = 'fixed'; });
watch(() => chaos.timeout.enabled, (v) => { if (v && !chaos.timeout.timeout_type) chaos.timeout.timeout_type = 'read'; });
watch(() => chaos.error.enabled, (v) => { if (v && !chaos.error.error_type) chaos.error.error_type = 'server_error'; });

// 点击混沌卡片头部（复选框以外区域）切换启用态；
// 命中 .n-checkbox 的点击由复选框自身的 v-model 处理，直接返回避免二次切换。
// 键盘用户仍通过复选框本身（Space 切换）操作，可访问性不受影响。
function toggleChaosHead(event, item) {
  if (event.target.closest('.n-checkbox')) return;
  item.enabled = !item.enabled;
}

/* naive 表单规则与 async-validator 同构：required/message/trigger/pattern 均可用 */
const formRules = {
  name: [{ required: true, message: '请输入规则名称', trigger: ['blur', 'input'] }],
  path: [
    { required: true, message: '请输入匹配路径', trigger: ['blur', 'input'] },
    { pattern: /^\//, message: '路径必须以 / 开头', trigger: ['blur', 'input'] },
  ],
  method: [{ required: true, message: '请选择方法', trigger: ['blur', 'change'] }],
};

/* ── 匹配路径查重（与「启用中」规则的匹配路径比对） ────────────────────
   输入匹配路径时 400ms 防抖调用 GET /rules/check-path 实时查重：
   命中重复即在字段下方给出提示（启用状态下 error、未启用 warning），
   并在重复出现时弹一次警告；保存为启用时拦截保存；页头「启用」开关
   打开时同样查重并提示。后端在新增/编辑/启用三处都做强校验兜底。 */
const pathConflict = ref(null); // 命中的启用中规则 {id, name, path, method}，无重复为 null
let pathCheckTimer = null;
let pathCheckSeq = 0;

/** 查重一次并更新 pathConflict；返回本次查询命中的规则（无重复为 null）。
    请求失败不阻塞编辑（清空提示），保存时后端仍会强校验。 */
async function checkPathConflict() {
  const path = (form.path || '').trim();
  if (!path) {
    pathConflict.value = null;
    return null;
  }
  const seq = ++pathCheckSeq;
  try {
    const res = await rulesApi.checkPath({
      path,
      exclude_id: isEdit.value ? Number(route.params.id) : undefined,
    });
    const conflict = res && res.conflict ? res.rule : null;
    // 仅采纳最新一次查询结果，避免快速输入时旧响应覆盖新结果
    if (seq === pathCheckSeq) pathConflict.value = conflict;
    return conflict;
  } catch {
    if (seq === pathCheckSeq) pathConflict.value = null;
    return null;
  }
}

/* 字段下方提示：启用状态下为 error（保存会被拦截），未启用为 warning */
const pathFeedback = computed(() => {
  const c = pathConflict.value;
  if (!c) return '';
  const tail = form.is_active ? '启用状态下不允许保存' : '启用该规则前请先修改匹配路径';
  return `匹配路径与启用中的规则 #${c.id}「${c.name}」重复，${tail}`;
});
const pathFeedbackStatus = computed(() => (form.is_active ? 'error' : 'warning'));

watch(
  () => form.path,
  () => {
    clearTimeout(pathCheckTimer);
    pathCheckTimer = setTimeout(async () => {
      const prev = pathConflict.value;
      const conflict = await checkPathConflict();
      if (conflict && (!prev || prev.id !== conflict.id)) {
        message.warning(`匹配路径与启用中的规则 #${conflict.id}「${conflict.name}」重复`);
      }
    }, 400);
  }
);

/* 页头「启用」开关打开时查重：与启用中的规则路径重复立刻提示不允许启用 */
watch(
  () => form.is_active,
  async (active) => {
    if (!active) return;
    const conflict = await checkPathConflict();
    if (conflict) {
      message.warning(`不允许启用：匹配路径与启用中的规则 #${conflict.id}「${conflict.name}」重复`);
    }
  }
);

/* 响应变量表：naive 表格无模板插槽，输入控件经 render 函数内联到单元格。
   编辑态直接双向绑定行数据（Antd 版本同思路）。 */
const varColumns = [
  {
    title: '变量名（key）',
    key: 'key',
    render(row) {
      return h(NInput, {
        value: row.key,
        'onUpdate:value': (v) => { row.key = v; },
        placeholder: '变量名',
        size: 'small',
      });
    },
  },
  {
    title: '显示名（alias）',
    key: 'alias',
    render(row) {
      return h(NInput, {
        value: row.alias,
        'onUpdate:value': (v) => { row.alias = v; },
        placeholder: '显示名（可选）',
        size: 'small',
      });
    },
  },
  {
    title: '类型',
    key: 'type',
    width: 120,
    render(row) {
      return h(NSelect, {
        value: row.type,
        'onUpdate:value': (v) => { row.type = v; },
        options: varTypeOptions,
        size: 'small',
      });
    },
  },
  {
    title: '操作',
    key: 'op',
    width: 80,
    render(row) {
      return h(
        NButton,
        { text: true, type: 'error', size: 'small', onClick: () => removeVar(row._uid) },
        { default: () => '删除' }
      );
    },
  },
];

// 变量行使用内部唯一 id 作为 row-key：
// key 字段由用户编辑且可为空，新增多行时会产生重复 key 并触发 Vue 警告。
let varUid = 0;
function addVar() {
  varUid += 1;
  form.response_variables.push({ _uid: `var-${varUid}`, key: '', alias: '', type: 'string' });
}
function removeVar(uid) {
  const idx = form.response_variables.findIndex((v) => v._uid === uid);
  if (idx >= 0) form.response_variables.splice(idx, 1);
}
// 提交前剥离内部字段，避免污染后端数据结构
function serializeVars() {
  return form.response_variables.map(({ _uid, ...rest }) => rest);
}

/* ── 接口详情（第五十五批）：请求/响应参数表 ──────────────────────────
   与响应变量表同一交互模式：naive 表格 render 函数内联输入控件、双向绑定
   行数据；行用内部 _uid 作 row-key（参数名可空可重，不能当 key）。
   位置取值 query/path/header/body，类型同响应变量类型枚举。 */
const apiInOptions = [
  { label: 'Query', value: 'query' },
  { label: '路径', value: 'path' },
  { label: '请求头', value: 'header' },
  { label: '请求体', value: 'body' },
];

const requestParamColumns = [
  {
    title: '参数名',
    key: 'name',
    render(row) {
      return h(NInput, {
        value: row.name,
        'onUpdate:value': (v) => { row.name = v; },
        placeholder: '参数名',
        size: 'small',
      });
    },
  },
  {
    title: '位置',
    key: 'in',
    width: 100,
    render(row) {
      return h(NSelect, {
        value: row.in,
        'onUpdate:value': (v) => { row.in = v; },
        options: apiInOptions,
        size: 'small',
      });
    },
  },
  {
    title: '类型',
    key: 'type',
    width: 110,
    render(row) {
      return h(NSelect, {
        value: row.type,
        'onUpdate:value': (v) => { row.type = v; },
        options: varTypeOptions,
        size: 'small',
      });
    },
  },
  {
    title: '必填',
    key: 'required',
    width: 70,
    align: 'center',
    render(row) {
      return h(NSwitch, {
        value: row.required,
        'onUpdate:value': (v) => { row.required = v; },
        size: 'small',
      });
    },
  },
  {
    title: '说明',
    key: 'note',
    render(row) {
      return h(NInput, {
        value: row.note,
        'onUpdate:value': (v) => { row.note = v; },
        placeholder: '用途 / 取值说明',
        size: 'small',
      });
    },
  },
  {
    title: '操作',
    key: 'op',
    width: 70,
    render(row) {
      return h(
        NButton,
        { text: true, type: 'error', size: 'small', onClick: () => removeApiRow(form.api_detail.request_params, row._uid) },
        { default: () => '删除' }
      );
    },
  },
];

const responseParamColumns = [
  {
    title: '字段名',
    key: 'name',
    render(row) {
      return h(NInput, {
        value: row.name,
        'onUpdate:value': (v) => { row.name = v; },
        placeholder: '响应字段名',
        size: 'small',
      });
    },
  },
  {
    title: '类型',
    key: 'type',
    width: 110,
    render(row) {
      return h(NSelect, {
        value: row.type,
        'onUpdate:value': (v) => { row.type = v; },
        options: varTypeOptions,
        size: 'small',
      });
    },
  },
  {
    title: '必填',
    key: 'required',
    width: 70,
    align: 'center',
    render(row) {
      return h(NSwitch, {
        value: row.required,
        'onUpdate:value': (v) => { row.required = v; },
        size: 'small',
      });
    },
  },
  {
    title: '说明',
    key: 'note',
    render(row) {
      return h(NInput, {
        value: row.note,
        'onUpdate:value': (v) => { row.note = v; },
        placeholder: '含义 / 取值说明',
        size: 'small',
      });
    },
  },
  {
    title: '操作',
    key: 'op',
    width: 70,
    render(row) {
      return h(
        NButton,
        { text: true, type: 'error', size: 'small', onClick: () => removeApiRow(form.api_detail.response_params, row._uid) },
        { default: () => '删除' }
      );
    },
  },
];

let apiUid = 0;
function newApiRow(withIn) {
  apiUid += 1;
  const row = { _uid: `api-${apiUid}`, name: '', type: 'string', required: false, note: '' };
  if (withIn) row.in = 'query';
  return row;
}
function addReqParam() {
  form.api_detail.request_params.push(newApiRow(true));
}
function addRespParam() {
  form.api_detail.response_params.push(newApiRow(false));
}
function removeApiRow(list, uid) {
  const idx = list.findIndex((r) => r._uid === uid);
  if (idx >= 0) list.splice(idx, 1);
}
// 提交前剥离内部字段并补齐规范形状（后端 _normalize_api_detail 同口径）
function serializeApiDetail() {
  const ad = form.api_detail || {};
  return {
    description: ad.description || '',
    request_params: (ad.request_params || []).map(({ _uid, ...rest }) => rest),
    response_params: (ad.response_params || []).map(({ _uid, ...rest }) => rest),
    response_example: ad.response_example || '',
  };
}
function withApiUid(list) {
  return (list || []).map((r) => {
    apiUid += 1;
    return { ...r, _uid: `api-${apiUid}` };
  });
}

// 测试面板
const testVisible = ref(false);
const testing = ref(false);
const testResult = ref(null);
const test = reactive({ method: 'POST', path: '', query_params: '', headers: '', body: '' });

function openTest() {
  test.method = form.method !== 'ALL' ? form.method : 'POST';
  test.path = form.path;
  testResult.value = null;
  testVisible.value = true;
}

function parseJsonSafe(text, fallback) {
  if (!text || !text.trim()) return fallback;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

async function runTest() {
  const query_params = parseJsonSafe(test.query_params, {});
  const headers = parseJsonSafe(test.headers, {});
  if (query_params === null || headers === null) {
    message.error('查询参数 / 请求头必须为合法 JSON');
    return;
  }
  testing.value = true;
  try {
    const payload = {
      method: test.method,
      path: test.path,
      query_params,
      headers,
      body: test.body,
      script_content: form.response_type === 'SCRIPT' ? form.script_content : null,
      sandbox_config: { ...sandbox, timeout: form.script_timeout },
      script_timeout: form.script_timeout,
      response_variables: serializeVars(),
      response_template: form.response_template,
    };
    testResult.value = await scriptsApi.test(payload);
  } catch (e) {
    testResult.value = { success: false, error: e.message };
  } finally {
    testing.value = false;
  }
}

function pretty(obj) {
  if (obj === null || obj === undefined) return '-';
  try {
    return JSON.stringify(obj, null, 2);
  } catch {
    return String(obj);
  }
}
function prettyText(text) {
  if (!text) return '-';
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

/* print 输出：字符串数组逐行拼接；空时展示占位 */
function printText(lines) {
  if (!Array.isArray(lines) || lines.length === 0) return '（无 print 输出）';
  return lines.join('\n');
}



  /* pathCheckTimer 清理随 composable 注册，与组件生命周期对齐 */
  onBeforeUnmount(() => {
    clearTimeout(pathCheckTimer);
  });

  /* ── buildPayload：handleSave 的 payload 构造 ────────────────────── */
  function buildPayload() {
  const chaosConfig =
    chaos.delay.enabled || chaos.timeout.enabled || chaos.error.enabled || chaos.disconnect.enabled
      ? JSON.parse(JSON.stringify(chaos))
      : null;

  const payload = {
    name: form.name,
    path: form.path,
    method: form.method,
    response_type: form.response_type,
    response_format: form.response_format === 'auto' ? null : form.response_format,
    static_body: form.response_type === 'STATIC' ? form.static_body : null,
    script_content: form.response_type === 'SCRIPT' ? form.script_content : null,
    script_timeout: form.script_timeout,
    sandbox_config: form.response_type === 'SCRIPT' ? { ...sandbox, timeout: form.script_timeout } : null,
    response_variables: form.response_type === 'SCRIPT' ? serializeVars() : null,
    response_template: form.response_type === 'SCRIPT' ? form.response_template : null,
    chaos_config: chaosConfig,
    // 接口详情（第五十五批）：静态/脚本模式都随规则保存（纯文档元数据）
    api_detail: serializeApiDetail(),
    is_active: form.is_active,
  };
  return payload;
}

  /* ── loadRule：编辑态回填 ────────────────────────────────────────── */
  async function loadRule() {
    if (!isEdit.value) return;
    const rule = await rulesApi.get(route.params.id);
    Object.assign(form, {
      name: rule.name,
      path: rule.path,
      method: rule.method,
      response_type: rule.response_type,
      response_format: rule.response_format || 'auto',
      static_body: rule.static_body ?? form.static_body,
      script_content: rule.script_content ?? '',
      script_timeout: rule.script_timeout ?? 5,
      response_variables: (rule.response_variables ?? []).map((v) => {
        varUid += 1;
        return { ...v, _uid: `var-${varUid}` };
      }),
      response_template: rule.response_template ?? '',
      is_active: rule.is_active,
    });
    // 接口详情回填（第五十五批）：参数行补内部 _uid 供表格 row-key 使用
    const ad = rule.api_detail || {};
    form.api_detail = {
      description: ad.description || '',
      request_params: withApiUid(ad.request_params),
      response_params: withApiUid(ad.response_params),
      response_example: ad.response_example || '',
    };
    if (rule.sandbox_config) Object.assign(sandbox, rule.sandbox_config);
    // 回填后记录基线，避免把「规则已选的包」误判为本次新增而触发依赖提示
    lastPkgSelection = [...sandbox.custom_packages];
    if (rule.chaos_config) {
      Object.assign(chaos.delay, rule.chaos_config.delay || {});
      Object.assign(chaos.timeout, rule.chaos_config.timeout || {});
      Object.assign(chaos.error, rule.chaos_config.error || {});
      Object.assign(chaos.disconnect, rule.chaos_config.disconnect || {});
    }
  }

  /* ── 辅助数据加载 ────────────────────────────────────────────────── */
  function loadSandboxInfo() {
    scriptsApi.sandboxInfo()
      .then((info) => { whitelistCategories.value = info.whitelist_categories || []; })
      .catch(() => {});
  }

  function loadPackages() {
    pkgsLoading.value = true;
    scriptsApi.listPackages()
      .then((data) => { packages.value = data.items || []; })
      .catch(() => {})
      .finally(() => { pkgsLoading.value = false; });
  }

  return {
    isEdit,
    // UI 状态
    helpVisible, advVisible, drawerWidth,
    // 状态
    form, sandbox, chaos,
    // 权限
    HIGH_RISK_KEYS, canHighRisk, highRiskTip,
    // 选项常量
    methodOptions, varTypeOptions, formatOptions, FORMAT_LABEL, FORMAT_EDITOR_LANG,
    // 计算属性
    headerSub, formatLabel, staticEditorLanguage, templateEditorLanguage, formatHint, formatHintFull,
    chaosEnabledCount, advBadgeText, importModeHint,
    pathFeedback, pathFeedbackStatus, pathConflict,
    // 表单
    formRules, checkPathConflict,
    // 沙箱
    toggleSandboxHead, validateFsDir, fsDirError, whitelistCategories,
    // 混沌
    toggleChaosHead,
    // 包
    packages, pkgsLoading, pkgOptions, pkgSelectFilter, onPkgSelect,
    // 变量表
    varColumns, addVar, removeVar, serializeVars,
    // 接口详情（第五十五批）
    apiInOptions, requestParamColumns, responseParamColumns,
    addReqParam, addRespParam, serializeApiDetail,
    // 测试面板
    testVisible, testing, testResult, test, openTest, runTest,
    pretty, prettyText, printText,
    // 方法
    buildPayload, loadRule, loadSandboxInfo, loadPackages,
  };
}
