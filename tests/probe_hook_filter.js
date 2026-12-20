// 临时探针：验证 createHookEchoFilter 在各种回显形态下是否泄漏钩子原文
const fs = require('fs');
const path = require('path');

// 从源文件提取 createHookEchoFilter 函数体
const src = fs.readFileSync(
  path.join(__dirname, '..', 'frontend', 'src', 'utils', 'terminal-connection.js'), 'utf8');
const start = src.indexOf('function createHookEchoFilter');
const end = src.indexOf('export class TerminalConnection');
const fnCode = src.slice(start, end);
const factory = new Function(fnCode + '\nreturn createHookEchoFilter;')();

const HOOK = "__mock_osc7(){ printf '\\033]7;file://%s%s\\a' " +
  '"${HOSTNAME:-localhost}" "$PWD"; }; ' +
  'case ";$PROMPT_COMMAND;" in *"__mock_osc7"*) :;; *) ' +
  'PROMPT_COMMAND="__mock_osc7"$(\'\\n\')' +
  '"${PROMPT_COMMAND:+$(\'\\n\')$PROMPT_COMMAND}";; esac; ' +
  'if [ -n "$ZSH_VERSION" ]; then case " ${precmd_functions[*]} " in ' +
  '*" __mock_osc7 "*) :;; *) precmd_functions+=(__mock_osc7);; esac; fi; ' +
  '__mock_osc7';

// 注意：上面 JS 字符串里 $('\\n') 不是 Python 源码——直接取后端常量更稳：
// 用 python 导出 CWD_HOOK 真值
const { execSync } = require('child_process');
const py = `import sys; sys.path.insert(0, r'D:\\Mock_Server\\backend');` +
  `from services.terminal_service import CWD_HOOK; import json; print(json.dumps(CWD_HOOK))`;
const REAL_HOOK = JSON.parse(execSync(
  `C:\\Python313\\python.exe -c "${py.replace(/"/g, '\\"')}"`, { encoding: 'utf8' }));

console.log('hook len =', REAL_HOOK.length, '| matches user paste =',
  REAL_HOOK.startsWith('__mock_osc7(){ printf \'\\033]7;file://%s%s\\a\''));

const enc = (s) => new TextEncoder().encode(s);
const dec = (u8) => new TextDecoder().decode(u8);

function run(name, chunks, { timeoutAdvance = 0 } = {}) {
  const f = factory(REAL_HOOK);
  let out = '';
  for (const c of chunks) {
    if (timeoutAdvance) {
      // 模拟超时：直接调用 feed（deadline 是墙钟，无法快进；用子进程+Date.now补丁太重，
      // 这里仅在需要时提示）
    }
    out += dec(f(enc(c)));
  }
  const leaked = out.includes('__mock_osc7') || out.includes('printf \'\\033]7');
  console.log((leaked ? 'LEAK ' : 'ok   ') + name +
    '  | out=' + JSON.stringify(out.slice(0, 160)));
  return leaked;
}

const H = REAL_HOOK;
const banner = 'Welcome to Ubuntu 22.04\r\nLast login: Mon Nov 30 10:00:00 2026\r\n';
const prompt = 'user@host:~$ ';
let leaks = 0;

// 1. 正常：banner + 回显 + \r\n + prompt，单块
leaks += run('1 单块 banner+回显+prompt', [banner + H + '\r\n' + prompt]) ? 1 : 0;
// 2. 回显跨块（从钩子中间切开）
leaks += run('2 回显跨块', [banner + H.slice(0, 100), H.slice(100) + '\r\n' + prompt]) ? 1 : 0;
// 3. 逐字节
const perByte = [];
perByte.push(banner);
for (const ch of H) perByte.push(ch);
perByte.push('\r\n' + prompt);
leaks += run('3 逐字节回显', perByte) ? 1 : 0;
// 4. MOTD 行插入回显中间（真实竞态形态）
const mid = Math.floor(H.length / 2);
leaks += run('4 MOTD 插入回显中间', [
  banner + H.slice(0, mid), '*** System restart required ***\r\n', H.slice(mid) + '\r\n' + prompt]) ? 1 : 0;
// 5. MOTD 行插在回显前
leaks += run('5 MOTD 在回显前', [banner, 'Authorized users only.\r\n', H + '\r\n' + prompt]) ? 1 : 0;
// 6. 回环 echo: 前缀
leaks += run('6 echo: 前缀', ['loopback-ssh ready\r\n', 'echo:' + H + '\n', 'echo:' + prompt]) ? 1 : 0;
// 7. 回显后只有 \n（无 \r）
leaks += run('7 行尾仅 \\n', [banner + H + '\n' + prompt]) ? 1 : 0;
// 8. 回显与提示符同块，无行尾（提示符紧贴）
leaks += run('8 回显后紧贴 prompt 无换行', [banner + H + prompt]) ? 1 : 0;
// 9. 两段 MOTD 分别插入回显头尾
leaks += run('9 MOTD 插入回显头尾', [
  H.slice(0, 20), '--- banner2 ---\r\n', H.slice(20, -20), '--- banner3 ---\r\n', H.slice(-20) + '\r\n' + prompt]) ? 1 : 0;
// 10. 空输出 + 无回显（超时冲洗路径走不到，验证纯直通）
leaks += run('10 无回显纯输出', [banner + prompt]) ? 1 : 0;

console.log('\n== 泄漏数:', leaks, '/ 10 ==');
