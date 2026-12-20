#!/usr/bin/env python3
"""PTY 实验：捕获 bash 对注入钩子的真实回显形态（docker python:3.12-slim + bash）。

场景：
  E1 提示符就绪后注入（readline 路径），cols=80
  E2 rc 加载期间注入（内核回显路径），cols=80
  E3 rc 慢速打印 MOTD 时注入（交错竞态），cols=80
  E4 提示符就绪后注入，cols=200（无换行回绕）
  E5 stty -echo 三明治后注入（验证 readline 是否仍自回显）
输出：/w/pty_probe_out.txt（repr 形式，可直接读）
"""
import os, pty, time, select, fcntl, termios, struct, sys, signal

HOOK = (
    "__mock_osc7(){ printf '\\033]7;file://%s%s\\a' "
    "\"${HOSTNAME:-localhost}\" \"$PWD\"; }; "
    "case \";$PROMPT_COMMAND;\" in *\"__mock_osc7\"*) :;; *) "
    "PROMPT_COMMAND=\"__mock_osc7\"$'\\n'"
    "\"${PROMPT_COMMAND:+$'\\n'$PROMPT_COMMAND}\";; esac; "
    "if [ -n \"$ZSH_VERSION\" ]; then case \" ${precmd_functions[*]} \" in "
    "*\" __mock_osc7 \"*) :;; *) precmd_functions+=(__mock_osc7);; esac; fi; "
    "__mock_osc7"
)

OUT = []


def log(s):
    OUT.append(s)


def run_case(name, cols, bash_args, feed_plan, total=2.6):
    """feed_plan: [(delay_seconds, bytes), ...] 相对启动时刻。"""
    pid, master = pty.fork()
    if pid == 0:
        os.environ['TERM'] = 'xterm-256color'
        os.environ['PS1'] = 'MOCKPROMPT$ '
        os.execvp('bash', ['bash'] + bash_args)
        os._exit(1)
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', 24, cols, 0, 0))
    start = time.time()
    buf = bytearray()
    plan = list(feed_plan)
    while time.time() - start < total:
        now = time.time() - start
        while plan and plan[0][0] <= now:
            _, data = plan.pop(0)
            os.write(master, data)
        r, _, _ = select.select([master], [], [], 0.05)
        if r:
            try:
                chunk = os.read(master, 65536)
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    os.close(master)
    try:
        os.waitpid(pid, 0)
    except OSError:
        pass

    data = bytes(buf)
    log('=' * 72)
    log('CASE %s  cols=%d  args=%s' % (name, cols, bash_args))
    log('len=%d  count("__mock_osc7")=%d' % (data.count(b'__mock_osc7'), data.count(b'__mock_osc7')))
    # 定位每个出现位置，输出前后 32 字节的 repr
    pos = 0
    idx = 0
    while True:
        i = data.find(b'__mock_osc7', pos)
        if i < 0:
            break
        idx += 1
        lo = max(0, i - 40)
        hi = min(len(data), i + 200)
        log('  hit#%d @%d  around: %r' % (idx, i, data[lo:hi]))
        pos = i + 1
    # 全文 repr（截断到 3000）
    log('  FULL: %r' % data[:3000])
    log('')


def main():
    # E1: 提示符就绪后注入
    run_case('E1-prompt-ready', 80,
             ['--noprofile', '--norc', '-i'],
             [(0.8, HOOK.encode() + b'\n')], total=2.2)
    # E2: rc 加载期间注入（rc sleep 1.5）
    with open('/tmp/slowrc', 'w') as f:
        f.write('sleep 1.5\n')
    run_case('E2-during-rc', 80,
             ['--noprofile', '--rcfile', '/tmp/slowrc', '-i'],
             [(0.2, HOOK.encode() + b'\n')], total=2.8)
    # E3: rc 慢速打印 MOTD 时注入
    with open('/tmp/motdrc', 'w') as f:
        f.write('for i in 1 2 3 4 5 6; do echo "=== MOTD line $i ==="; sleep 0.15; done\n')
    run_case('E3-motd-interleave', 80,
             ['--noprofile', '--rcfile', '/tmp/motdrc', '-i'],
             [(0.35, HOOK.encode() + b'\n')], total=2.6)
    # E4: cols=200
    run_case('E4-cols200', 200,
             ['--noprofile', '--norc', '-i'],
             [(0.8, HOOK.encode() + b'\n')], total=2.2)
    # E5: stty -echo 三明治
    run_case('E5-stty-sandwich', 80,
             ['--noprofile', '--norc', '-i'],
             [(0.8, b'stty -echo\n'),
              (1.0, HOOK.encode() + b'\nstty echo\n')], total=2.6)
    # E6: 内核回显期注入 + 提示符就绪后（双份）——慢 rc，钩子在 rc 期注入
    run_case('E6-double-echo', 80,
             ['--noprofile', '--rcfile', '/tmp/slowrc', '-i'],
             [(0.2, HOOK.encode() + b'\n')], total=3.4)

    with open('/w/pty_probe_out.txt', 'w') as f:
        f.write('\n'.join(OUT))
    print('done, %d cases' % (len([l for l in OUT if l.startswith('CASE')])))


if __name__ == '__main__':
    main()
