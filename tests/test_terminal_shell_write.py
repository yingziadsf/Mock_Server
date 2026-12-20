# -*- coding: utf-8 -*-
"""terminal_shell_write 单测（exec 通道写回脚本：生成 + 输出解析）

用法：python tests/test_terminal_shell_write.py
不连服务器、不需要远端 shell：只校验生成的 POSIX sh 脚本包含必要动作、
路径被安全引用（无命令注入），以及 MOCK_* 标记解析正确。
"""
import os
import shlex
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backend"))

from services import terminal_shell_write as sw  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  PASS:", name)
    else:
        FAILED.append("%s -> %s" % (name, detail))
        print("  FAIL:", name, "->", detail)


print("[W1] 写回脚本包含全部必要动作")
cmd = sw.build_write_command("/data/app/conf.yml", 1700000000)
check("解析软链（不断链）", 'readlink -f "$p"' in cmd)
check("临时文件用 $$ 命名", 't="$rp.mocktmp.$$"' in cmd)
check("trap 兜底清理临时文件", "trap 'rm -f \"$t\"' EXIT INT TERM" in cmd)
check("base64 从 stdin 解码写入", 'base64 -d > "$t"' in cmd)
check("还原原文件权限位", 'chmod "$m" "$t"' in cmd and "stat -c %a" in cmd)
check("还原原文件属主", 'chown "$o" "$t"' in cmd and "stat -c %u:%g" in cmd)
check("原子替换用 mv -f 到真实路径", 'mv -f "$t" "$rp"' in cmd)
check("mtime 冲突检测", "MOCK_CONFLICT" in cmd and '"1700000000"' in cmd)
check("成功回吐 size:mtime", "MOCK_OK $meta" in cmd)
check("路径被引用", shlex.quote("/data/app/conf.yml") in cmd)

print("[W2] 不做冲突检测时 expect 为空")
cmd2 = sw.build_write_command("/data/app/conf.yml", None)
check("expect 为空字符串", 'if [ -n "" ]' in cmd2)

print("[W3] 路径安全：含空格/引号/$()/分号也不会注入")
evil = "/tmp/a b'; touch /tmp/PWNED; echo $(id) `id`"
cmd3 = sw.build_write_command(evil, None)
check("恶意路径整体被 shlex.quote", shlex.quote(evil) in cmd3)
# 脚本里除引用外的位置不应出现裸的注入片段
check("没有裸的 touch /tmp/PWNED", cmd3.count("touch /tmp/PWNED") == 1)
check("赋值语句只有一处 p=", cmd3.count("p=" + shlex.quote(evil)) == 1)

print("[W4] sudo 变体")
cmd4 = sw.build_write_command("/etc/hosts", 1, sudo=True)
check("用 sudo -n sh -c 包裹", cmd4.startswith("sudo -n sh -c "))
check("内层脚本仍是完整脚本", "MOCK_OK" in cmd4 and "readlink -f" in cmd4)

print("[W5] 输出解析")
r = sw.parse_write_output(b"MOCK_OK 12:1700000001\n", 0)
check("成功解析 size/mtime",
      r["ok"] and r["size"] == 12 and r["mtime"] == 1700000001, str(r))
r = sw.parse_write_output(b"MOCK_CONFLICT 1700000009\n", 9)
check("冲突带当前 mtime",
      (not r["ok"]) and r["code"] == "conflict" and r["current"] == 1700000009,
      str(r))
r = sw.parse_write_output(b"MOCK_CONFLICT missing\n", 9)
check("文件被删判冲突", (not r["ok"]) and r["code"] == "conflict"
      and r["detail"] == "missing", str(r))
r = sw.parse_write_output(b"MOCK_ERR write_failed\n", 3)
check("写临时文件失败", (not r["ok"]) and r["code"] == "write_failed", str(r))
r = sw.parse_write_output(b"MOCK_ERR no_cwd\n", 2)
check("相对路径被拒", (not r["ok"]) and r["code"] == "no_cwd", str(r))
r = sw.parse_write_output(b"sudo: a password is required\n", 1)
check("无标记 → exec 失败并带原文",
      (not r["ok"]) and r["code"] == "exec" and "password" in r["detail"], str(r))
r = sw.parse_write_output(b"", None)
check("空输出 → exec 失败", (not r["ok"]) and r["code"] == "exec", str(r))
r = sw.parse_write_output(b"noise\r\nMOCK_OK 3:4\r\n", 0)
check("标记前有噪声也能解析",
      r["ok"] and r["size"] == 3 and r["mtime"] == 4, str(r))

print("")
print("%d passed, %d failed, %d total" % (len(PASSED), len(FAILED),
                                          len(PASSED) + len(FAILED)))
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
