# -*- coding: utf-8 -*-
"""shell 通道取文件 · 单元测试（扫描器 / 命令模板 / 载荷解码）。

不依赖服务与 SSH：纯字节流协议验证。
用法：python tests/test_shell_fetch_scan.py
"""
import base64
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.terminal_shell_fetch import (  # noqa: E402
    BASE64_LIMIT, FetchScanner, build_exec_command, build_fetch_command,
    decode_payload, new_sess, validate_token,
)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  PASS:", name)
    else:
        FAILED.append("%s -> %s" % (name, detail))
        print("  FAIL:", name, "->", detail)


def make_stream(sess, seq, payload, size=None, readable=1, pre=b"", post=b""):
    if size is None:
        size = len(payload) * 3 // 4
    b64 = base64.b64encode(payload)
    begin = b"\x1b]__MOCKF;" + sess.encode() + b";" + str(seq).encode() + \
        b";" + str(size).encode() + b";" + str(readable).encode() + b"\x07"
    end = b"\x1b]__MOCKFE;" + sess.encode() + b";" + str(seq).encode() + b"\x07"
    return pre + begin + b64 + end + post


def run_scanner(sess, seq, stream, chunks=None):
    scan = FetchScanner(sess, seq)
    outs = []
    result = None
    if chunks is None:
        out, result = scan.feed(stream)
        return out, result
    pos = 0
    while pos < len(stream):
        step = chunks if isinstance(chunks, int) else chunks[0]
        piece = stream[pos:pos + step]
        pos += step
        out, res = scan.feed(piece)
        outs.append(out)
        if res is not None:
            result = res
    return b"".join(outs), result


def main():
    print("== 命令模板 / 校验 ==")
    sess, seq = new_sess(), 7
    cmd = build_fetch_command("a b'c.txt", sess, seq)
    check("命令含会话标记", (";%s;" % sess) in cmd, cmd[:80])
    check("命令含序号", (";%d;" % seq) in cmd)
    check("命令单行", "\n" not in cmd and "\r" not in cmd)
    check("命令用 POSIX \\033（不用 \\e）", "\\033]__MOCKF" in cmd and "\\e" not in cmd)
    check("stty 用子 shell + trap 恢复", cmd.startswith("(") and
          "trap 'stty \"$save\" 2>/dev/null' EXIT INT TERM" in cmd)
    check("base64 走 head 上限", "| head -c %d" % BASE64_LIMIT in cmd)
    check("token 单引号转义", "'a b'\"'\"'c.txt'" in cmd, cmd)
    check("起始标记带可读/大小两位",
          ("__MOCKF;%s;%s;%%s;%%s\\a'" % (sess, seq)) in cmd, cmd)

    check("空路径拒绝", validate_token("") is not None)
    check("控制字符拒绝", validate_token("a\nb") is not None)
    check("超长路径拒绝", validate_token("a" * 5000) is not None)
    check("正常路径放行", validate_token("/tmp/正常 文件.txt") is None)

    exec_cmd = build_exec_command("./x.txt", "/srv/app")
    check("exec 命令先 cd 再试读", exec_cmd.startswith("cd /srv/app 2>/dev/null;"))
    check("exec 不可读退出码 9", "exit 9" in exec_cmd)
    check("exec 无 cwd 时不带 cd", not build_exec_command("x").startswith("cd "))

    print("== 扫描器：整块 ==")
    payload = ("你好，世界\n" * 200).encode("utf-8")
    stream = make_stream(sess, seq, payload,
                         pre=b"motd line\r\n$ ", post=b"\r\n$ ")
    out, res = run_scanner(sess, seq, stream)
    check("整块命中结果", res is not None)
    check("整块直通内容不变", out == b"motd line\r\n$ \r\n$ ", out)
    check("整块载荷完整", res and decode_payload(res)[0] == payload)

    print("== 扫描器：任意分块 ==")
    for step in (1, 3, 7, 64, 4096):
        out, res = run_scanner(sess, seq, stream, chunks=step)
        ok = res is not None and decode_payload(res)[0] == payload and \
            out == b"motd line\r\n$ \r\n$ "
        check("分块 %d 字节一致" % step, ok,
              "out=%r res=%s" % (out[:40], res is not None))

    print("== 扫描器：多段输出与假标记 ==")
    other = make_stream("deadbeef", 99, b"other")
    stream2 = b"before" + other + b"middle" + make_stream(sess, seq, b"x") + b"after"
    out, res = run_scanner(sess, seq, stream2)
    check("异会话标记原样直通", b"deadbeef" in out and b"before" in out)
    check("异会话标记不影响本次捕获", res is not None and decode_payload(res)[0] == b"x")
    check("捕获后内容继续直通", out.endswith(b"after"))

    print("== 扫描器：空文件 / 不可读 ==")
    out, res = run_scanner(sess, seq, make_stream(sess, seq, b"", size=0, readable=1))
    check("空文件 readable=1 size=0", res is not None and res["readable"] == 1
          and res["size"] == 0 and decode_payload(res)[0] == b"")
    out, res = run_scanner(sess, seq, make_stream(sess, seq, b"", size=-1, readable=0))
    check("不可读标记 readable=0", res is not None and res["readable"] == 0)

    print("== 扫描器：标记不闭合（上限中止）==")
    scan = FetchScanner(sess, seq)
    begin = b"\x1b]__MOCKF;" + sess.encode() + b";" + str(seq).encode() + b";0;1\x07"
    out, res = scan.feed(begin + b"A" * (300 * 1024))
    check("未达上限不中止", res is None and out == b"")
    out, res = scan.feed(b"B" * (5 * 1024 * 1024))
    check("超上限中止并回吐", res is not None and res.get("aborted") is True
          and len(out) > 4 * 1024 * 1024)

    print("== 载荷解码 ==")
    data, truncated = decode_payload({"b64": base64.b64encode(b"abc"), "size": 3})
    check("正常解码", data == b"abc" and not truncated)
    data, truncated = decode_payload({"b64": base64.b64encode(b"abcdef")[:6],
                                      "size": 6})
    check("截断载荷可解且标 truncated", data.startswith(b"abc") and truncated)
    try:
        decode_payload({"b64": b"abcde", "size": 1})
        check("非法 base64 报错", False)
    except ValueError:
        check("非法 base64 报错", True)

    print()
    print("PASSED: %d" % len(PASSED))
    if FAILED:
        print("FAILED: %d" % len(FAILED))
        for f in FAILED:
            print("  -", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
