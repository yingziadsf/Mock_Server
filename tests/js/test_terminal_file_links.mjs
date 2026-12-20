/* terminal-file-links · looksLikeFileName 单测（node 直跑）
 * 覆盖：提权/容器会话下「SFTP 探测不到但值得挂乐观链接」的候选规则。
 * 用法：node tests/js/test_terminal_file_links.mjs
 */
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const src = fs.readFileSync(
  path.join(HERE, '../../frontend/src/utils/terminal-file-links.js'), 'utf8');
const start = src.indexOf('export function looksLikeFileName');
const end = src.indexOf('\n}\n', start) + 2;
if (start < 0 || end <= start) throw new Error('looksLikeFileName 提取失败');
const looksLikeFileName = new Function(
  src.slice(start, end).replace('export function', 'function') + '\nreturn looksLikeFileName;')();

let pass = 0;
let fail = 0;
const rec = (name, ok, detail = '') => {
  if (ok) { pass += 1; console.log('PASS ' + name); }
  else { fail += 1; console.log('FAIL ' + name + (detail ? ' -> ' + detail : '')); }
};

/* 正例：目录列表里真实存在的文件名 */
for (const t of [
  'dbc_admin.sh', 'svc_mod_40.out', 'app.log', 'file.tar.gz', 'a.b',
  '/opt/rootfiles/dbc_loader.sh', '~/notes.md', './run.sh',
]) {
  rec('file: ' + t, looksLikeFileName(t) === true, JSON.stringify(t));
}

/* 负例：ls -l / date / 用户 / 数字 / 命令，不能变成链接 */
for (const t of [
  'root', 'total', '1', '176', 'Dec', '2026-12-04', '12:16',
  '-rw-r--r--', 'drwx------', '..', '.', 'sudo', 'ls', 'cat',
  'file.', '.sh', '.bashrc', '.env', '1234.56',
]) {
  rec('not file: ' + t, looksLikeFileName(t) === false, JSON.stringify(t));
}

rec('empty', looksLikeFileName('') === false);
rec('too long', looksLikeFileName('a'.repeat(300) + '.sh') === false);

console.log('---');
console.log(`total=${pass + fail} pass=${pass} fail=${fail}`);
process.exit(fail ? 1 : 0);
