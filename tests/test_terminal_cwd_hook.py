# -*- coding: utf-8 -*-
"""test_terminal_cwd_hook：OSC7 钩子失效检测与重注入。

覆盖两层：
  A. 纯逻辑（不需要服务/SSH）——
     LineAssembler 按键还原、切换命令识别、密码提示识别、OutputProbe
     备用屏幕/OSC7 计数、ShellSwitchWatch 四道闸门与终态。
  B. 桥接集成（假 chan + 假 ws 直接驱动 TerminalConnection）——
     su 成功 → 注入一行钩子 + 下发 cwd_hook 控制帧；
     密码错（旧 shell 又吐 OSC7）→ 放弃；
     vim（备用屏幕）→ 不注入；
     su 停在 Password: → 不注入。

被修复的 bug：`su -` / `sudo -i` / `docker exec … bash` 启动新 shell 进程，
不继承 PROMPT_COMMAND，会话开头的 OSC7 钩子随之消失 → 前端 cwd 停旧目录
→ 终端里的文件名不再变成可点击链接。

用法：python tests/test_terminal_cwd_hook.py
"""
import asyncio
import os
import queue as _queue
import socket
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backend"))

from services import terminal_cwd_hook as cwd_hook          # noqa: E402
from services.terminal_service import (                      # noqa: E402
    CWD_HOOK, CWD_HOOK_REINJECT, TerminalConnection,
)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  PASS:", name)
    else:
        FAILED.append("%s -> %s" % (name, detail))
        print("  FAIL:", name, "->", detail)


# ══════════════════════════════════════════════════════════════════
# A. 纯逻辑
# ══════════════════════════════════════════════════════════════════
def test_is_shell_switch():
    print("[A1] 切换命令识别")
    positives = [
        "su",
        "su -",
        "su - root",
        "su root",
        "sudo -i",
        "sudo -s",
        "sudo su -",
        "sudo -u root bash",
        "sudo bash -l",
        "bash",
        "zsh",
        "sh",
        "bash -i",
        "bash -l",
        "/bin/bash",
        "/usr/bin/zsh -l",
        "docker exec -it web bash",
        "docker exec -it web sh",
        "docker run --rm -it alpine sh",
        "podman exec -it c bash",
        "kubectl exec -it pod -- bash",
        "nsenter -t 1 -m -u -i -n sh",
        "chroot /mnt /bin/bash",
        "ssh root@10.0.0.1",
        "tmux new -s work",
        "screen -S work",
        "cd /tmp && su - root",
        "echo hi; su -",
        "ls | su",
    ]
    for line in positives:
        check("switch: %s" % line, cwd_hook.is_shell_switch_command(line))

    negatives = [
        "",
        "ls -al",
        "cd /var/log",
        "cat demo.txt",
        "sudo ls -al",
        "sudo systemctl restart nginx",
        "bash build.sh",
        "bash ./test.sh --verbose",
        "sh script.sh",
        "su -c 'ls /root'",
        "su --command 'id'",
        "docker ps",
        "docker logs -f web",
        "kubectl get pods",
        "grep -r su .",
        "echo 'bash'",
        "python3 manage.py runserver",
        "ssh-keygen -t rsa",
    ]
    for line in negatives:
        check("no-switch: %s" % (line or "<empty>"),
              not cwd_hook.is_shell_switch_command(line))


def test_line_assembler():
    print("[A2] 按键流还原命令行")
    a = cwd_hook.LineAssembler()
    check("单行提交", a.feed(b"su -\r") == ["su -"])
    check("退格", a.feed(b"su -x\x7f\x7f\r") == ["su "])
    check("Ctrl+U 清行", a.feed(b"garbage\x15su -\r") == ["su -"])
    check("Ctrl+C 清行", a.feed(b"garbage\x03su -\r") == ["su -"])
    check("方向键忽略", a.feed(b"su -\x1b[A\x1b[B\r") == ["su -"])
    check("多行粘贴", a.feed(b"cd /tmp\rls\r") == ["cd /tmp", "ls"])
    check("空行提交", a.feed(b"\r") == [""])
    check("中文路径不干扰", a.feed("cd 目录\r".encode("utf-8")) == ["cd 目录"])
    check("CRLF 只算一次内容", a.feed(b"ls\r\n") == ["ls", ""])
    check("Ctrl+W 删词", a.feed(b"su - root -x\x17\r") == ["su - root "])

    # 注入前必须确认「用户输入行为空」：未提交的字符、方向键（历史回溯）都算非空
    b = cwd_hook.LineAssembler()
    check("初始行为空", not b.has_pending())
    b.feed(b"ls")
    check("敲了半行 → 非空", b.has_pending())
    b.feed(b"\r")
    check("回车提交后 → 空", not b.has_pending())
    b.feed(b"\x1b[A")
    check("方向键（历史回溯）→ 非空", b.has_pending())
    b.feed(b"\x15")
    check("Ctrl+U 清行 → 空", not b.has_pending())
    b.feed(b"ls\x03")
    check("Ctrl+C 中断 → 空", not b.has_pending())


def test_password_prompt():
    print("[A3] 密码提示识别")
    yes = [
        "Password: ",
        "password:",
        "Password:",
        "[sudo] password for alice: ",
        "root@host's password: ",
        "Enter passphrase: ",
        "密码：",
        "输入密码: ",
        "\x1b[1mPassword:\x1b[0m ",
        "user@host:~$ su -\r\nPassword: ",
    ]
    for s in yes:
        check("pwd: %r" % s, cwd_hook.looks_like_password_prompt(s))

    no = [
        "",
        "[root@host ~]# ",
        "user@host:~$ ",
        "Password: wrong",
        "Last login: Fri Dec  4 10:00:00 2026",
        "请输入用户名: ",
        "OK\r\n[root@host ~]#",
    ]
    for s in no:
        check("nopwd: %r" % s, not cwd_hook.looks_like_password_prompt(s))


def test_output_probe():
    print("[A4] 输出流探针")
    p = cwd_hook.OutputProbe()
    p.feed(b"hello\x1b]7;file://h/tmp\x07 world")
    check("OSC7 计数 1", p.osc7_count == 1, p.osc7_count)
    p.feed(b"\x1b]7;file://h/root\x07\x1b]7;file://h/a\x07")
    check("OSC7 计数 3", p.osc7_count == 3, p.osc7_count)
    check("默认非备用屏幕", p.alt_screen is False)

    p.feed(b"\x1b[?1049h")
    check("进入 vim 类备用屏幕", p.alt_screen is True)
    p.feed(b"\x1b[?1049l")
    check("退出备用屏幕", p.alt_screen is False)

    # 跨块切割：OSC7 前缀被切开，carry 兜住后半段
    q = cwd_hook.OutputProbe()
    q.feed(b"abc\x1b]")
    q.feed(b"7;file://h/x\x07")
    check("跨块 OSC7 计数", q.osc7_count == 1, q.osc7_count)

    # 同一序列不会被 carry 重复计数
    r = cwd_hook.OutputProbe()
    r.feed(b"\x1b]7;file://h/x\x07tail")
    before = r.osc7_count
    r.feed(b"more")
    check("carry 不重复计数", r.osc7_count == before, r.osc7_count)

    s = cwd_hook.OutputProbe()
    s.feed(b"x" * 100 + b"\x1b[31mPassword: \x1b[0m")
    check("尾部去 ANSI 后可见", "Password: " in s.visible_tail, s.visible_tail[-40:])


class _StubProbe(object):
    def __init__(self, osc7=0, alt=False, tail=""):
        self.osc7_count = osc7
        self.alt_screen = alt
        self.visible_tail = tail


def test_watch_gates():
    print("[A5] 等待窗四道闸门")
    probe = _StubProbe()
    w = cwd_hook.ShellSwitchWatch(0.0, 0)
    check("静默不足 → wait",
          w.evaluate(0.2, probe, 0.0, 0.0) == ("wait", "output_active"))
    check("就绪 → inject",
          w.evaluate(1.0, probe, 0.0, 0.0) == ("inject", "ok"))

    w2 = cwd_hook.ShellSwitchWatch(0.0, 5)
    check("旧 shell 又吐 OSC7 → stop",
          w2.evaluate(1.0, _StubProbe(osc7=6), 0.0, 0.0)
          == ("stop", "old_shell_alive"))
    w2b = cwd_hook.ShellSwitchWatch(0.0, 5)
    check("OSC7 宽限期内不判定",
          w2b.evaluate(0.2, _StubProbe(osc7=6), 0.0, 0.0)[0] == "wait")

    check("备用屏幕 → wait",
          cwd_hook.ShellSwitchWatch(0.0, 0).evaluate(
              1.0, _StubProbe(alt=True), 0.0, 0.0) == ("wait", "alt_screen"))
    check("密码提示 → wait",
          cwd_hook.ShellSwitchWatch(0.0, 0).evaluate(
              2.0, _StubProbe(tail="Password: "), 0.0, 0.0)
          == ("wait", "password_prompt"))
    check("输入静默不足 → wait",
          cwd_hook.ShellSwitchWatch(0.0, 0).evaluate(1.0, probe, 0.0, 0.8)
          == ("wait", "input_active"))
    check("用户输入行非空 → wait",
          cwd_hook.ShellSwitchWatch(0.0, 0).evaluate(
              1.0, probe, 0.0, 0.0, True) == ("wait", "input_pending"))
    check("超时 → stop",
          cwd_hook.ShellSwitchWatch(0.0, 0).evaluate(
              99.0, probe, 98.0, 98.0) == ("stop", "timeout"))

    w3 = cwd_hook.ShellSwitchWatch(0.0, 0)
    w3.injected = True
    check("已注入 → stop", w3.evaluate(1.0, probe, 0.0, 0.0) == ("stop", "injected"))


def test_hook_text_portable():
    print("[A6] 重注入文本的 shell 可移植性")
    text = CWD_HOOK_REINJECT
    check("不含 bash 专属 $'...'", "$'" not in text, text[:60])
    check("保留 OSC7 输出与函数名", "__mock_osc7" in text and "]7;file://" in text)
    check("zsh 分支收进 eval",
          "eval 'case" in text and "precmd_functions+=(__mock_osc7)" in text)
    check("幂等检测仍在", 'case ";$PROMPT_COMMAND;"' in text)
    check("末句立即出一次 OSC7", text.rstrip().endswith("__mock_osc7"))
    # 与首屏钩子的锚点必须一致（前端过滤器按前 11 字节定位）
    check("锚点与 CWD_HOOK 一致", text[:11] == CWD_HOOK[:11],
          (text[:11], CWD_HOOK[:11]))
    # POSIX 语法检查：本机 sh 能 -n 通过（git-bash 的 sh 为 POSIX 模式 bash）
    import subprocess
    try:
        r = subprocess.run(["sh", "-n", "-c", text], capture_output=True)
        check("sh -n 语法通过", r.returncode == 0,
              r.stderr.decode("utf-8", "replace")[:200])
    except Exception as e:  # noqa: BLE001
        check("sh -n 语法通过（跳过）", True, str(e))


# ══════════════════════════════════════════════════════════════════
# B. 桥接集成（假 chan / 假 ws）
# ══════════════════════════════════════════════════════════════════
class FakeChan(object):
    def __init__(self):
        self.sent = []
        self.closed = False
        self._q = _queue.Queue()

    def recv(self, n):
        try:
            return self._q.get(timeout=0.05)
        except _queue.Empty:
            raise socket.timeout()

    def sendall(self, data):
        self.sent.append(data)

    def settimeout(self, t):
        pass

    def resize_pty(self, width=0, height=0):
        pass

    def close(self):
        self.closed = True

    def push(self, data):
        self._q.put(data)


class FakeWS(object):
    def __init__(self):
        self.frames = []

    async def send_json(self, obj):
        self.frames.append(obj)

    async def send_bytes(self, data):
        self.frames.append({"__bin__": data})


def make_conn():
    row = types.SimpleNamespace(
        id=1, name="t", host="127.0.0.1", port=22, username="u",
        auth_type="password", secret_encrypted="", passphrase_encrypted=None)
    conn = TerminalConnection(FakeWS(), "u", 1, row, "tok", 80, 24, "127.0.0.1")
    chan = FakeChan()
    conn.chan = chan
    conn.start_pumps()
    # watchdog 会在 15s 后校验 token / transport；测试只需管钳位，直接停掉
    if conn._watchdog_task is not None:
        conn._watchdog_task.cancel()
        conn._watchdog_task = None
    return conn, chan


async def stop_conn(conn, chan):
    conn.closed = True
    for t in (conn._pump_task, conn._hook_task):
        if t is not None:
            t.cancel()
    chan.close()


async def wait_until(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(0.05)
    return False


def injections(chan):
    return [d for d in chan.sent if b"__mock_osc7" in d]


async def test_integration_su_success():
    print("[B1] su 成功 → 重注入并下发控制帧")
    conn, chan = make_conn()
    try:
        await conn.send_input(b"su -\r")
        await asyncio.sleep(0.05)
        check("切换命令已开等待窗", conn._shell_watch is not None)

        chan.push(b"Password: ")
        await asyncio.sleep(0.25)
        check("Password 提示期不注入", not injections(chan))

        await conn.send_input(b"rootpass\r")
        chan.push(b"Last login: Fri Dec  4 10:01:00 2026\r\n"
                  b"[root@host ~]# ")
        ok = await wait_until(lambda: bool(injections(chan)), 5.0)
        check("静默后注入钩子", ok)
        dumped = b"".join(injections(chan))
        check("注入文本为重注入版",
              CWD_HOOK_REINJECT.encode("ascii") in dumped)
        check("不再发 Ctrl+U（不抹用户输入）", b"\x15" not in dumped,
              dumped[:20])
        frames = [f for f in conn.ws.frames
                  if isinstance(f, dict) and f.get("type") == "cwd_hook"]
        check("下发 cwd_hook 控制帧", len(frames) == 1, conn.ws.frames)
        check("帧里带钩子原文", frames
              and frames[0].get("cmd") == CWD_HOOK_REINJECT)
        check("等待窗已收尾", conn._shell_watch is None)
    finally:
        await stop_conn(conn, chan)


async def test_integration_su_failure():
    print("[B2] 密码错（旧 shell 又吐 OSC7）→ 放弃")
    conn, chan = make_conn()
    try:
        await conn.send_input(b"su -\r")
        chan.push(b"Password: ")
        await asyncio.sleep(0.1)
        await conn.send_input(b"wrong\r")
        # 旧 shell 的钩子照常出提示符 → OSC7
        chan.push(b"su: Authentication failure\r\n"
                  b"\x1b]7;file://host/home/user\x07[user@host ~]$ ")
        ok = await wait_until(lambda: conn._shell_watch is None, 4.0)
        check("等待窗被取消", ok)
        await asyncio.sleep(1.0)
        check("没有注入", not injections(chan))
    finally:
        await stop_conn(conn, chan)


async def test_integration_alt_screen():
    print("[B3] 交互程序（备用屏幕）→ 不注入")
    conn, chan = make_conn()
    try:
        await conn.send_input(b"docker exec -it web bash\r")
        chan.push(b"\x1b[?1049h\x1b[H\x1b[2J--- VIM ---")
        await asyncio.sleep(1.6)
        check("vim 中不注入", not injections(chan))
    finally:
        await stop_conn(conn, chan)


async def test_integration_password_wait():
    print("[B4] 停在 Password: 不注入")
    conn, chan = make_conn()
    try:
        await conn.send_input(b"sudo -i\r")
        chan.push(b"[sudo] password for user: ")
        await asyncio.sleep(1.8)
        check("密码提示期不注入", not injections(chan))
        check("等待窗仍在等", conn._shell_watch is not None)
    finally:
        await stop_conn(conn, chan)


async def test_integration_docker_no_password():
    print("[B5] docker exec（无密码）→ 直接注入")
    conn, chan = make_conn()
    try:
        await conn.send_input(b"docker exec -it web bash\r")
        chan.push(b"root@container:/# ")
        ok = await wait_until(lambda: bool(injections(chan)), 5.0)
        check("无密码场景也能注入", ok)
    finally:
        await stop_conn(conn, chan)


async def test_integration_normal_command():
    print("[B6] 普通命令不触发")
    conn, chan = make_conn()
    try:
        await conn.send_input(b"ls -al\r")
        chan.push(b"total 0\r\n[user@host ~]$ ")
        await asyncio.sleep(1.2)
        check("未开等待窗", conn._shell_watch is None)
        check("未注入", not injections(chan))
    finally:
        await stop_conn(conn, chan)


async def test_integration_typed_input_kept():
    print("[B7] 用户已敲半行命令 → 不注入（不抹输入），提交后再注入")
    conn, chan = make_conn()
    try:
        await conn.send_input(b"sudo -i\r")
        chan.push(b"root@host:~# ")
        await asyncio.sleep(0.2)
        await conn.send_input(b"ls -al /var")  # 提示符刚出，用户已经在敲命令
        await asyncio.sleep(1.6)
        check("有未提交输入时不注入", not injections(chan))
        check("等待窗仍在等", conn._shell_watch is not None)

        await conn.send_input(b"\r")           # 用户提交
        chan.push(b"total 0\r\nroot@host:~# ")
        ok = await wait_until(lambda: bool(injections(chan)), 5.0)
        check("提交后在新提示符处注入", ok)
        dumped = b"".join(injections(chan))
        check("注入未带 Ctrl+U", b"\x15" not in dumped, dumped[:20])
    finally:
        await stop_conn(conn, chan)


def test_inject_gate():
    print("[A6] 通用注入闸门（pty_fetch / 钩子重注入共用）")
    probe = cwd_hook.OutputProbe()
    probe.feed(b"root@host:~# ")
    check("静默且在提示符 → 放行",
          cwd_hook.injection_block_reason(probe, 10.0, 0.0, 0.0, False) is None)
    check("输出刚有活动 → 拦",
          cwd_hook.injection_block_reason(probe, 10.0, 9.9, 0.0, False)
          == "output_active")
    check("输入刚有活动 → 拦",
          cwd_hook.injection_block_reason(probe, 10.0, 0.0, 9.9, False)
          == "input_active")
    check("输入行非空 → 拦",
          cwd_hook.injection_block_reason(probe, 10.0, 0.0, 0.0, True)
          == "input_pending")

    alt = cwd_hook.OutputProbe()
    alt.feed(b"\x1b[?1049h")
    check("备用屏幕（vim/less/top）→ 拦",
          cwd_hook.injection_block_reason(alt, 10.0, 0.0, 0.0, False)
          == "alt_screen")

    pwd = cwd_hook.OutputProbe()
    pwd.feed(b"Password: ")
    check("密码提示 → 拦",
          cwd_hook.injection_block_reason(pwd, 10.0, 0.0, 0.0, False)
          == "password_prompt")
    check("每种原因都有中文说明",
          all(k in cwd_hook.INJECT_BLOCK_TEXT
              for k in ("alt_screen", "output_active", "input_active",
                        "password_prompt", "input_pending")))


async def test_integration_pty_fetch_guard():
    print("[B8] pty_fetch 注入护栏：全屏/未提交输入一律拒绝，且不再发 Ctrl+U")
    from services.terminal_service import TerminalError

    conn, chan = make_conn()
    try:
        # ① 备用屏幕（vim/less/top）里点文件链接：必须拒绝，不能把命令打进文档
        chan.push(b"\x1b[?1049h")
        await asyncio.sleep(0.2)
        try:
            await conn.pty_fetch("a.txt", timeout=0.5)
            check("全屏程序中拒绝注入", False, "未抛错")
        except TerminalError as e:
            check("全屏程序中拒绝注入", e.code == "shell_busy", str(e.code))
        check("全屏时未注入任何字节", not injections(chan))

        # ② 命令行上有未提交输入：拒绝（否则会搅乱/清掉用户敲了一半的命令）
        chan.push(b"\x1b[?1049l")
        await asyncio.sleep(0.2)
        await conn.send_input(b"ls -al /var")
        await asyncio.sleep(0.6)
        try:
            await conn.pty_fetch("a.txt", timeout=0.5)
            check("输入行非空时拒绝注入", False, "未抛错")
        except TerminalError as e:
            check("输入行非空时拒绝注入", e.code == "shell_busy", str(e.code))
        check("拒绝时未注入任何字节", not injections(chan))

        # ③ 干净提示符：允许注入，且注入内容不带 Ctrl+U
        # （shell_fetch 注入的命令不含 __mock_osc7，不能用 injections() 过滤）
        await conn.send_input(b"\r")
        chan.push(b"\x1b[2Jroot@host:~# ")
        await asyncio.sleep(0.8)
        try:
            await conn.pty_fetch("a.txt", timeout=0.6)
        except Exception:  # noqa: BLE001
            pass  # 收不到标记必然超时，这里只关心注入内容
        dumped = b"".join(chan.sent)
        check("干净提示符下已注入", b"__MOCKF" in dumped, dumped[:40])
        check("注入不带 Ctrl+U（不抹用户输入）", b"\x15" not in dumped,
              dumped[:20])
    finally:
        await stop_conn(conn, chan)


async def main():
    test_is_shell_switch()
    test_line_assembler()
    test_password_prompt()
    test_output_probe()
    test_watch_gates()
    test_inject_gate()
    test_hook_text_portable()
    await test_integration_su_success()
    await test_integration_su_failure()
    await test_integration_alt_screen()
    await test_integration_password_wait()
    await test_integration_docker_no_password()
    await test_integration_normal_command()
    await test_integration_typed_input_kept()
    await test_integration_pty_fetch_guard()

    print("\n%d passed, %d failed, %d total"
          % (len(PASSED), len(FAILED), len(PASSED) + len(FAILED)))
    if FAILED:
        for f in FAILED:
            print("  FAILED:", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
