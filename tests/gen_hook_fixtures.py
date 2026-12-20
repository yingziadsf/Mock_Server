#!/usr/bin/env python3
"""从 pty_probe_out.txt / pty_probe2_out.txt 提取真实回显字节流 → fixtures JSON。
夹具供 tests/test_hook_echo_filter.cjs 内嵌真实形态断言用。"""
import ast, base64, json, re, sys
sys.path.insert(0, r'D:\Mock_Server\backend')
from services.terminal_service import CWD_HOOK, CWD_HOOK_REINJECT

def extract(path):
    text = open(path, encoding='utf-8').read()
    cases = {}
    cur = None
    for line in text.splitlines():
        m = re.match(r'CASE (\S+)', line)
        if m:
            cur = m.group(1)
            continue
        if cur and line.strip().startswith('FULL:'):
            m2 = re.search(r"FULL: (b'.*'|b\".*\")\s*$", line.strip())
            if not m2:
                print('WARN: no FULL parse for', cur, line[:80], file=sys.stderr)
                cur = None
                continue
            data = ast.literal_eval(m2.group(1))
            cases[cur] = base64.b64encode(data).decode('ascii')
            cur = None
    return cases

cases = {}
cases.update(extract(r'D:\Mock_Server\tests\pty_probe_out.txt'))
cases.update(extract(r'D:\Mock_Server\tests\pty_probe2_out.txt'))
out = {
    '_note': '真机 PTY 回显字节流（docker bash/zsh/dash + pty.fork 采集，probe_pty_echo*.py 可再生）',
    'hook': CWD_HOOK,
    # su/sudo -i/docker exec 后重注入用的 POSIX 安全版（形态与 hook 一致，
    # 只是文本换了；前端过滤器按传入文本动态构建，测试用同一份）
    'hook_reinject': CWD_HOOK_REINJECT,
    'cases': cases,
}
with open(r'D:\Mock_Server\tests\hook_echo_fixtures.json', 'w', encoding='utf-8') as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print('cases:', ', '.join(sorted(cases)))
