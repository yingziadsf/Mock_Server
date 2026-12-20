# -*- coding: utf-8 -*-
"""terminal_shell_fs 单测（exec 通道只读文件命令：生成 + 输出解析）

用法：python tests/test_terminal_shell_fs.py
不连服务器、不需要远端 shell：校验生成的 POSIX sh 脚本包含必要动作、路径与
查询串被安全引用（无命令注入），以及 MOCK* 标记解析正确（含噪声行、失败情形、
grep 无命中退出码 1、载荷截断等）。本机若装有 sh（Linux / git-bash），额外跑
一段真实执行冒烟；没有则跳过。
"""
import os
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backend"))

from services import terminal_shell_fs as fs  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  PASS:", name)
    else:
        FAILED.append("%s -> %s" % (name, detail))
        print("  FAIL:", name, "->", detail)


# ══════════════════════════════════════════════════════════════════
# 命令生成
# ══════════════════════════════════════════════════════════════════
print("[F1] 批量探测命令（hover /file/stat）")
cmd = fs.build_stat_command(["a.txt", "/etc/hosts", "~/b c.txt"], "/var/log")
check("cd 到前端跟踪的 CWD", "cd " + shlex.quote("/var/log") in cmd)
check("CWD 失效时 base 置空（不回落家目录）",
      'base=""; cd' in cmd and '&& base="$PWD"' in cmd)
check("~ 用 $HOME 展开（不交给 shell）",
      'case "$p" in "~") p="$HOME";; "~/"*) p="$HOME/${p#~/}";; esac' in cmd)
check("相对路径按 $base 拼接", 'p="$base/$p"' in cmd)
check("base 为空时相对路径置空", 'else p=""; fi' in cmd)
check("存在性用 [ -e ]", '[ ! -e "$p" ]' in cmd)
check("类型区分 目录/普通文件/其它",
      '[ -d "$p" ]; then t=d' in cmd and '[ -f "$p" ]; then t=f' in cmd
      and "else t=o; fi" in cmd)
check("可读性用 [ -r ]", '[ -r "$p" ]; then rd=1' in cmd)
check("GNU stat 优先", 'stat -c %s:%Y "$p"' in cmd)
check("BSD/busybox stat 回落", 'stat -f %z:%m "$p"' in cmd)
check("stat 用 || 回落", "2>/dev/null || stat -f" in cmd)
check("逐路径一条 MOCKSTAT 且带 idx",
      "MOCKSTAT 0 " in cmd and "MOCKSTAT 1 " in cmd and "MOCKSTAT 2 " in cmd)
check("不存在也输出标记（exists=0）", "0 - 0 0 0 %s" in cmd)
check("路径被引用", shlex.quote("a.txt") in cmd
      and shlex.quote("~/b c.txt") in cmd)

print("[F2] 路径 / 查询串安全：含空格、引号、$()、分号也不注入")
evil = "/tmp/a b'; touch /tmp/PWNED; echo $(id) `id`"
cmd2 = fs.build_stat_command([evil], "'; rm -rf /; echo '")
check("恶意路径整体被 shlex.quote", shlex.quote(evil) in cmd2)
check("恶意 CWD 整体被 shlex.quote", shlex.quote("'; rm -rf /; echo '") in cmd2)
check("裸注入片段只出现在引用里", cmd2.count("touch /tmp/PWNED") == 1)
check("没有裸的 rm -rf /", cmd2.count("rm -rf /") == 1)
scmd = fs.build_search_command(evil, "", "x'; cat /etc/shadow; echo '", False,
                              False, 201, 8192)
check("查询串整体被 shlex.quote",
      shlex.quote("x'; cat /etc/shadow; echo '") in scmd)
check("查询串没有裸的 cat /etc/shadow", scmd.count("cat /etc/shadow") == 1)

print("[F3] 单路径命令包含必要动作")
info = fs.build_info_command("/data/a.log", "/data", sniff=8192, with_wc=True)
check("info 输出 MOCKINFO", "MOCKINFO" in info)
check("info 读前 N 字节做嗅探", "head -c 8192" in info and "MOCKHEAD" in info)
check("info 载荷走 base64 单行", "| base64 | tr -d '\\n'" in info)
check("info 带 wc -l 总行数", "wc -l <" in info and "MOCKWC" in info)
check("末行无换行符时 +1", "tail -c 1" in info and "n=$((n + 1))" in info)
check("sniff=0 不读 head",
      "MOCKHEAD" not in fs.build_info_command("/a", "", sniff=0))
check("with_wc=False 不统计行数",
      "MOCKWC" not in fs.build_info_command("/a", "", sniff=0, with_wc=False))

lines = fs.build_lines_command("/data/a.log", "/data", 10, 5, 4096, 8192, True)
check("行区间用 sed -n 'a,bp'",
      "sed -n '10,14p;14q'" in lines and "MOCKLINES" in lines)
check("行区间读到 b 行即停（q）", ";14q'" in lines)
check("行区间载荷按原始字节截断", "head -c 4096" in lines)
check("行号从 1 开始（start<1 归一）",
      "sed -n '1,5p;5q'" in fs.build_lines_command("/a", "", 0, 5, 4096))
check("行区间同样带 MOCKINFO/MOCKWC",
      "MOCKINFO" in lines and "MOCKWC" in lines)

tail = fs.build_tail_command("/data/a.log", "/data", 500, 2097152, 8192, True)
check("tail 用 tail -n N", "tail -n 500" in tail and "MOCKTAIL" in tail)

read = fs.build_read_command("/data/a.log", "/data", 2097152)
check("整文件走 base64 < 文件", 'base64 < "$p"' in read and "MOCKDATA" in read)
check("base64 先去换行再截断（避免少截一截）",
      "tr -d '\\n' | head -c 2796204" in read)
check("截断点按 base64 字符数（4/3 膨胀）",
      "head -c %d" % ((2097152 // 3 + 1) * 4) in read)

dl = fs.build_download_command("/data/a.log", "/data")
check("下载校验存在+可读",
      '[ ! -f "$p" ] || [ ! -r "$p" ]' in dl and "MOCKERR not_readable" in dl)
check("下载不截断（流式边收边解）", "head -c" not in dl and 'base64 < "$p"'
      in dl)
check("下载失败有退出码", "exit 9" in dl)

print("[F4] 搜索命令")
s1 = fs.build_search_command("/a.log", "", "foo", False, False, 201, 8192)
check("固定串用 -F", "-F " in s1 and "-E " not in s1)
check("正则用 -E", "-E " in fs.build_search_command(
    "/a.log", "", "fo+", True, False, 201, 8192))
check("忽略大小写用 -i", "-i " in fs.build_search_command(
    "/a.log", "", "foo", False, True, 201, 8192))
check("带 -n -a -m 上限", "-n -a -m 201" in s1)
check("模式前有 -- 防止被当选项", "-- " in s1)
check("命中区有起止标记", "MOCKHITS\\n" in s1 and "MOCKHITSEND" in s1)
check("回吐 grep 退出码（区分无命中与失败）", "rc=$?" in s1)

print("[F5] 无 CWD 时不生成 cd")
check("cwd 为空 → base 置空且无 cd",
      "cd " not in fs.build_stat_command(["/a"], "")
      and 'base="";' in fs.build_stat_command(["/a"], ""))


# ══════════════════════════════════════════════════════════════════
# 输出解析
# ══════════════════════════════════════════════════════════════════
print("[F6] 批量探测输出解析")
out = (b"MOCKSTAT 0 1 f 1 12 1700000000 /var/log/a.log\n"
       b"MOCKSTAT 1 0 - 0 0 0 /var/log/nope\n"
       b"MOCKSTAT 2 1 d 1 0 1700000001 /var/log/dir\n")
r = fs.parse_stat_output(out, [0, 1, 2])
check("三条全部解析", r["ok"] and len(r["items"]) == 3, str(r))
check("文件：exists/type/size/mtime/path",
      r["items"][0]["exists"] and r["items"][0]["type"] == "f"
      and r["items"][0]["size"] == 12 and r["items"][0]["mtime"] == 1700000000
      and r["items"][0]["path"] == "/var/log/a.log", str(r["items"][0]))
check("不存在：exists=False 且保留路径",
      (not r["items"][1]["exists"]) and r["items"][1]["path"] == "/var/log/nope",
      str(r["items"][1]))
check("目录：type=d", r["items"][2]["type"] == "d", str(r["items"][2]))
check("路径含空格不被切碎",
      fs.parse_stat_output(b"MOCKSTAT 0 1 f 1 1 2 /a b/c d.log\n",
                           [0])["items"][0]["path"] == "/a b/c d.log")
check("标记前有噪声也能解析",
      fs.parse_stat_output(b"cd: bad\nnoise\r\nMOCKSTAT 0 1 f 1 1 2 /a\n",
                           [0])["ok"])
check("缺标记 → 失败（不能当不存在）",
      (not fs.parse_stat_output(out, [0, 1, 2, 3])["ok"])
      and "缺失" in fs.parse_stat_output(out, [0, 1, 2, 3])["detail"])
check("无任何标记 → 失败",
      (not fs.parse_stat_output(b"", [0])["ok"])
      and fs.parse_stat_output(b"", [0])["code"] == "exec")
check("MOCKERR → 失败并带 code",
      fs.parse_stat_output(b"MOCKERR no_cwd\n", [0])["code"] == "no_cwd")
check("空路径解析成空串",
      fs.parse_stat_output(b"MOCKSTAT 0 0 - 0 0 0 \n", [0])["items"][0]["path"]
      == "")

print("[F7] 单路径输出解析")
out = (b"noise line\n"
       b"MOCKINFO 1 f 1 12 1700000000 /var/log/a.log\n"
       b"MOCKHEAD " + b"aGVsbG8=" + b"\n"
       b"MOCKWC 5\n")
r = fs.parse_fs_output(out)
check("MOCKINFO 字段解析",
      r["ok"] and r["exists"] and r["type"] == "f" and r["readable"]
      and r["size"] == 12 and r["mtime"] == 1700000000
      and r["path"] == "/var/log/a.log", str(r))
check("MOCKHEAD 载荷解码", r["head"] == b"hello", repr(r["head"]))
check("MOCKWC 总行数", r["total_lines"] == 5, r["total_lines"])
check("未请求的载荷为 None",
      r["lines"] is None and r["tail"] is None and r["data"] is None
      and r["hits"] is None)
r = fs.parse_fs_output(b"MOCKINFO 0 - 0 0 0 /nope\n")
check("不存在：exists=False、type=-", r["ok"] and not r["exists"]
      and r["type"] == "-", str(r))
r = fs.parse_fs_output(b"MOCKINFO 1 f 0 12 1 /root/a\n")
check("存在但不可读：readable=False", r["ok"] and r["exists"]
      and not r["readable"], str(r))
r = fs.parse_fs_output(b"MOCKINFO 1 d 1 0 1 /root/dir\n")
check("目录：type=d", r["type"] == "d")
r = fs.parse_fs_output(b"MOCKINFO 1 f 1 4 1 /a\nMOCKDATA " + b"YWJjZA==\n")
check("MOCKDATA 整文件载荷", r["data"] == b"abcd", repr(r["data"]))
r = fs.parse_fs_output(b"MOCKINFO 1 f 1 4 1 /a\nMOCKLINES " + b"bDEK\n")
check("MOCKLINES 行区间载荷", r["lines"] == b"l1\n", repr(r["lines"]))
r = fs.parse_fs_output(b"MOCKINFO 1 f 1 4 1 /a\nMOCKTAIL " + b"dDEK\n")
check("MOCKTAIL 末尾载荷", r["tail"] == b"t1\n", repr(r["tail"]))
check("载荷内含空白也能解码（协议要求单行，tr -d '\\n' 保证）",
      fs.parse_fs_output(b"MOCKINFO 1 f 1 5 1 /a\nMOCKHEAD aGVs bG8=\n"
                         )["head"] == b"hello")
check("空载荷解码成空字节",
      fs.parse_fs_output(b"MOCKINFO 1 f 1 0 1 /a\nMOCKHEAD \n")["head"] == b"")
check("非法 base64 → payload 失败",
      (not fs.parse_fs_output(b"MOCKINFO 1 f 1 1 1 /a\nMOCKHEAD @@@@\n")["ok"])
      and fs.parse_fs_output(
          b"MOCKINFO 1 f 1 1 1 /a\nMOCKHEAD @@@@\n")["code"] == "payload")
check("无 MOCKINFO → 失败（绝不当作空结果）",
      (not fs.parse_fs_output(b"bash: base64: command not found\n")["ok"])
      and fs.parse_fs_output(b"")["code"] == "exec")
check("MOCKERR → 失败并带 code",
      fs.parse_fs_output(b"MOCKERR not_readable\n")["code"] == "not_readable")
check("wc 缺失时 total_lines 为 None",
      fs.parse_fs_output(b"MOCKINFO 1 f 1 1 1 /a\n")["total_lines"] is None)

print("[F8] 搜索命中区解析")
base = b"MOCKINFO 1 f 1 10 1 /a.log\nMOCKHEAD \n"
r = fs.parse_fs_output(base + b"MOCKHITS\n3:foo bar\n9:baz\nMOCKHITSEND 0\n")
check("命中区按行收集", r["ok"] and r["hits"] == b"3:foo bar\n9:baz",
      repr(r["hits"]))
check("结束标记带回退出码 0", r["hits_rc"] == 0 and not r["hits_truncated"])
r = fs.parse_fs_output(base + b"MOCKHITS\nMOCKHITSEND 1\n")
check("无命中（退出码 1）不是失败",
      r["ok"] and r["hits"] == b"" and r["hits_rc"] == 1)
r = fs.parse_fs_output(base + b"MOCKHITS\nMOCKHITSEND 2\n")
check("grep 报错（退出码 2）可被调用方识别", r["ok"] and r["hits_rc"] == 2)
r = fs.parse_fs_output(base + b"MOCKHITS\n3:foo\n")
check("输出被截断（无结束标记）→ truncated",
      r["ok"] and r["hits_truncated"] and r["hits"] == b"3:foo"
      and r["hits_rc"] is None)
r = fs.parse_fs_output(base + b"MOCKHITS\n7:\xff\xfe binary\nMOCKHITSEND 0\n")
check("命中内容二进制安全", r["hits"] == b"7:\xff\xfe binary", repr(r["hits"]))
check("命中行不会与标记混淆（行首必为行号:）",
      fs.parse_fs_output(base + b"MOCKHITS\n5:MOCKHITSEND 0\nMOCKHITSEND 0\n"
                         )["hits"] == b"5:MOCKHITSEND 0")
check("没有 MOCKHITS 标记 → hits 为 None",
      fs.parse_fs_output(base)["hits"] is None)

print("[F9] base64 解码")
check("空输入 → 空字节", fs.decode_b64(b"") == b"")
check("含换行/空白", fs.decode_b64(b"aGVs\nbG8=\n") == b"hello")
check("缺 padding 自动补", fs.decode_b64(b"aGVsbG8") == b"hello")
try:
    fs.decode_b64(b"@@@@")
    check("非法 base64 抛 ValueError", False, "未抛错")
except ValueError:
    check("非法 base64 抛 ValueError", True)


# ══════════════════════════════════════════════════════════════════
# 真实 sh 冒烟（有 sh 才跑：Linux / git-bash；本机无 sh 自动跳过）
# ══════════════════════════════════════════════════════════════════
def _run_sh(sh, cmd):
    p = subprocess.run([sh, "-c", cmd], capture_output=True)
    return p.stdout


def test_real_shell():
    print("[F10] 真实 sh 执行冒烟（本机无 sh 时跳过）")
    sh = shutil.which("sh")
    if not sh:
        check("无 sh → 跳过真实执行", True)
        return
    tmp = tempfile.mkdtemp(prefix="mockfs")
    try:
        posix = _run_sh(sh, "cd %s && pwd -P" % shlex.quote(tmp)).decode()
        posix = posix.strip()
        if not posix:
            check("取到 POSIX 临时目录", False, tmp)
            return
        with open(os.path.join(tmp, "a.log"), "wb") as f:
            f.write(b"l1\nl2\nl3\nl4\nl5")     # 末行无换行符
        with open(os.path.join(tmp, "b.txt"), "wb") as f:
            f.write(b"hello world\n")
        os.mkdir(os.path.join(tmp, "sub"))

        out = _run_sh(sh, fs.build_stat_command(["a.log", "b.txt", "sub",
                                                 "nope", "~/x"], posix))
        r = fs.parse_stat_output(out, [0, 1, 2, 3, 4])
        check("真实 sh：批量探测成功", r["ok"], out[:200])
        if not r["ok"]:
            return
        it = r["items"]
        check("真实 sh：文件存在且大小正确",
              it[0]["exists"] and it[0]["type"] == "f" and it[0]["size"] == 11,
              str(it.get(0)))
        check("真实 sh：路径为 CWD 拼接的绝对路径",
              it[0]["path"] == posix + "/a.log", it[0]["path"])
        check("真实 sh：目录 type=d", it[2]["type"] == "d", str(it.get(2)))
        check("真实 sh：不存在 exists=False", not it[3]["exists"], str(it.get(3)))
        check("真实 sh：~ 展开为 $HOME 下的绝对路径",
              it[4]["path"].startswith("/") and "~" not in it[4]["path"],
              it[4]["path"])

        out = _run_sh(sh, fs.build_info_command("a.log", posix, sniff=8192,
                                                with_wc=True))
        r = fs.parse_fs_output(out)
        check("真实 sh：info + head + wc",
              r["ok"] and r["size"] == 11 and r["head"] == b"l1\nl2\nl3\nl4\nl5"
              and r["total_lines"] == 5, str(r)[:300])

        out = _run_sh(sh, fs.build_lines_command("a.log", posix, 2, 2, 4096,
                                                 8192, True))
        r = fs.parse_fs_output(out)
        check("真实 sh：行区间 [2,3]",
              r["ok"] and r["lines"] == b"l2\nl3\n" and r["total_lines"] == 5,
              str(r)[:300])

        out = _run_sh(sh, fs.build_tail_command("a.log", posix, 2, 4096, 8192,
                                                True))
        r = fs.parse_fs_output(out)
        check("真实 sh：末尾 2 行", r["ok"] and r["tail"] == b"l4\nl5",
              str(r)[:300])

        out = _run_sh(sh, fs.build_read_command("b.txt", posix, 2097152))
        r = fs.parse_fs_output(out)
        check("真实 sh：整文件读取", r["ok"] and r["data"] == b"hello world\n",
              str(r)[:300])

        out = _run_sh(sh, fs.build_search_command("a.log", posix, "l3", False,
                                                  False, 201, 8192))
        r = fs.parse_fs_output(out)
        check("真实 sh：grep 命中",
              r["ok"] and r["hits"] == b"3:l3" and r["hits_rc"] == 0,
              str(r)[:300])

        out = _run_sh(sh, fs.build_search_command("a.log", posix, "zzz", False,
                                                  False, 201, 8192))
        r = fs.parse_fs_output(out)
        check("真实 sh：grep 无命中（退出码 1）",
              r["ok"] and r["hits"] == b"" and r["hits_rc"] == 1, str(r)[:300])

        out = _run_sh(sh, fs.build_download_command("b.txt", posix))
        check("真实 sh：下载流是合法 base64",
              fs.decode_b64(out) == b"hello world\n", out[:80])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


test_real_shell()

print("")
print("%d passed, %d failed, %d total" % (len(PASSED), len(FAILED),
                                          len(PASSED) + len(FAILED)))
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
