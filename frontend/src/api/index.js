import request from './request';

export const authApi = {
  login: (data) => request.post('/auth/login', data),
  /* 活动心跳续期：只在用户真实操作时由 useIdleSession 调用。
     与业务请求解耦，避免轮询把已离开的用户永久续命。 */
  refresh: () => request.post('/auth/refresh'),
  me: () => request.get('/auth/me'),
  /* 自助改密（仅需登录）：强制改密流程与用户改自己密码都走这里 */
  changePassword: (data) => request.post('/auth/change-password', data),
};

export const rulesApi = {
  list: (params) => request.get('/rules', { params }),
  /* 匹配路径实时查重：path 与「启用中」规则比对，exclude_id 编辑时排除自身 */
  checkPath: (params) => request.get('/rules/check-path', { params }),
  create: (data) => request.post('/rules', data),
  get: (id) => request.get(`/rules/${id}`),
  update: (id, data) => request.put(`/rules/${id}`, data),
  remove: (id) => request.delete(`/rules/${id}`),
  toggle: (id) => request.patch(`/rules/${id}/toggle`),
};

export const logsApi = {
  list: (params) => request.get('/logs', { params }),
  // 详情按需拉取：列表接口不带报文大字段（性能瘦身），打开详情时才取完整记录
  get: (id) => request.get(`/logs/${id}`),
  stats: () => request.get('/logs/stats'),
  clear: () => request.delete('/logs'),
  remove: (id) => request.delete(`/logs/${id}`),
};

export const scriptsApi = {
  test: (data) => request.post('/scripts/test', data),
  /* 脚本实时语法检查（编辑器波浪线）：只编译不执行，返回 {errors, warnings} */
  check: (data) => request.post('/scripts/check', data),
  /* 沙箱策略信息：白名单分类展示（导入模块问号提示数据源） */
  sandboxInfo: () => request.get('/scripts/sandbox-info'),
  /* 自定义第三方包仓库（系统设置页维护，规则编辑页选择）。
     列表项含 name / version / dependencies / dep_status（none|ok|missing）。 */
  listPackages: () => request.get('/scripts/packages'),
  uploadPackage: (formData) =>
    request.post('/scripts/upload-package', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }),
  removePackage: (filename) =>
    request.delete(`/scripts/package/${encodeURIComponent(filename)}`),
};

export const settingsApi = {
  /* 系统设置（data/settings.json）：monitor_refresh_interval 等 */
  get: () => request.get('/settings'),
  update: (data) => request.put('/settings', data),
  /* 时间服务连通性探测（系统设置页）：超时按探测超时动态覆盖 */
  testTimeService: (data, timeoutMs) =>
    request.post('/settings/time-service/test', data, {
      timeout: timeoutMs || 30000,
    }),
};

export const aiApi = {
  /* AI 生成规则脚本：可能含多轮模型调用，超时按请求覆盖（默认 30s 不够） */
  generateScript: (data) =>
    request.post('/ai/generate-script', data, { timeout: 300000 }),
  /* 模型连通性探测（系统设置页） */
  testConnection: (data) =>
    request.post('/ai/test-connection', data, { timeout: 30000 }),
};

export const usersApi = {
  list: (params) => request.get('/users', { params }),
  create: (data) => request.post('/users', data),
  update: (id, data) => request.put(`/users/${id}`, data),
  remove: (id) => request.delete(`/users/${id}`),
  uploadAvatar: (id, formData) =>
    request.post(`/users/${id}/avatar`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }),
  removeAvatar: (id) => request.delete(`/users/${id}/avatar`),
};

export const rolesApi = {
  list: () => request.get('/roles'),
  create: (data) => request.post('/roles', data),
  update: (id, data) => request.put(`/roles/${id}`, data),
  remove: (id) => request.delete(`/roles/${id}`),
};

/* Web 终端（仿 Xshell）：会话 CRUD。SSH 通道走 WebSocket（utils/terminal-connection.js），
   不经 axios；凭据（密码/私钥）只入站不出站，列表仅回 has_secret 标记。 */
export const terminalApi = {
  listSessions: () => request.get('/terminal/sessions'),
  createSession: (data) => request.post('/terminal/sessions', data),
  updateSession: (id, data) => request.put(`/terminal/sessions/${id}`, data),
  removeSession: (id) => request.delete(`/terminal/sessions/${id}`),
  /* 分享：候选用户列表（仅需 terminal:use）+ 整体替换某会话的分享对象 */
  shareCandidates: () => request.get('/terminal/share-candidates'),
  updateShares: (id, userIds) =>
    request.put(`/terminal/sessions/${id}/shares`, { user_ids: userIds }),
  /* 个人偏好（按账号入库）：设置面板 / 界面偏好 / 每会话字符集。
     localStorage 只是首屏缓存，换浏览器或清缓存后由此恢复 */
  getPreferences: () => request.get('/terminal/preferences'),
  savePreferences: (data) => request.put('/terminal/preferences', data),
  /* ── 远程文件（SFTP）：终端 Ctrl+点击文件名 → 查看/编辑 ──
     download 走 octet-stream 直通（传输加密中间件不加密非 JSON 响应），
     responseType blob 直接拿原始字节；timeout 0 = 大文件下载不限时 */
  statFiles: (data) => request.post('/terminal/file/stat', data),
  openFile: (data) => request.post('/terminal/file/open', data),
  readFile: (data) => request.post('/terminal/file/read', data),
  writeFile: (data) => request.post('/terminal/file/write', data),
  fileMeta: (data) => request.post('/terminal/file/meta', data),
  fileLines: (data) => request.post('/terminal/file/lines', data),
  fileSearch: (data) => request.post('/terminal/file/search', data),
  fileTail: (data) => request.post('/terminal/file/tail', data),
  downloadFile: (data) =>
    request.post('/terminal/file/download', data, {
      responseType: 'blob',
      timeout: 0,
    }),
};

/* 权限字典：编码必须与后端 core/permissions.py 的 PERMISSIONS 一致。
   页面按 code 判断按钮显隐，按 label 渲染选项与标签。 */
export const PERMISSION_LIST = [
  { code: 'log:delete', label: '删除请求日志' },
  { code: 'rule:delete', label: '删除规则' },
  { code: 'rule:update', label: '修改规则' },
  { code: 'user:create', label: '新增用户' },
  { code: 'user:update', label: '修改用户' },
  { code: 'user:delete', label: '删除用户' },
  { code: 'system:manage', label: '系统设置与包管理' },
  { code: 'terminal:use', label: '使用 Web 终端' },
];

export const PERMISSION_LABELS = Object.fromEntries(
  PERMISSION_LIST.map((p) => [p.code, p.label])
);
