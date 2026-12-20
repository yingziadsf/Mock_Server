#!/usr/bin/env python3
"""PTY 实验二：zsh / dash 对注入钩子的回显形态（对照 bash）。"""
import os, pty, time, select, fcntl, termios, struct, signal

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


def run_case(name, prog, args, cols, feed_plan, total=2.6, env_extra=None):
    pid, master = pty.fork()
    if pid == 0:
        os.environ['TERM'] = 'xterm-256color'
        os.environ['PS1'] = 'MOCKPROMPT$ '
        if env_extra:
            os.environ.update(env_extra)
        os.execvp(prog, [prog] + args)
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
    log('CASE %s prog=%s args=%s cols=%d' % (name, prog, args, cols))
    # 统计「完整钩子行」出现次数：以 __mock_osc7(){ 开头的连续段
    n_start = data.count(b"__mock_osc7(){ printf")
    log('  line-copies=%d  total-len=%d' % (n_start, len(data)))
    pos = 0
    idx = 0
    while True:
        i = data.find(b"__mock_osc7(){ printf", pos)
        if i < 0:
            break
        idx += 1
        lo = max(0, i - 30)
        hi = min(len(data), i + 120)
        log('  copy#%d @%d: %r' % (idx, i, data[lo:hi]))
        pos = i + 1
    log('  FULL: %r' % data[:2600])
    log('')


def main():
    # zsh：就绪后注入 / rc 期注入
    run_case('Z1-zsh-prompt', 'zsh', ['-f', '-i'], 80,
             [(0.8, HOOK.encode() + b'\n')], total=2.2)
    with open('/tmp/zslowrc', 'w') as f:
        f.write('sleep 1.5\n')
    run_case('Z2-zsh-during-rc', 'zsh', ['-f', '-i'], 80,
             [(0.2, HOOK.encode() + b'\n')], total=2.8,
             env_extra={'ZDOTDIR': '/tmp/zdot'})
    os.makedirs('/tmp/zdot', exist_ok=True)
    with open('/tmp/zdot/.zshrc', 'w') as f:
        f.write('sleep 1.5\n')
    run_case('Z2b-zsh-during-zshrc', 'zsh', ['-i'], 80,
             [(0.2, HOOK.encode() + b'\n')], total=2.8)
    # dash：无 readline，纯内核回显
    run_case('D1-dash', 'dash', ['-i'], 80,
             [(0.8, HOOK.encode() + b'\n')], total=2.2)
    # zsh stty 三明治
    run_case('Z3-zsh-stty', 'zsh', ['-f', '-i'], 80,
             [(0.8, b'stty -echo\n'),
              (1.0, HOOK.encode() + b'\nstty echo\n')], total=2.6)

    with open('/w/pty_probe2_out.txt', 'w') as f:
        f.write('\n'.join(OUT))
    print('done')


if __name__ == '__main__':
    main()
