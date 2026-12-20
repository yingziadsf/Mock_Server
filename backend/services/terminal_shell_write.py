# -*- coding: utf-8 -*-
"""Web 终端 · exec 通道写回远端文件（不走 SFTP、不碰用户 PTY）。

为什么不用 SFTP 写：
  · SFTP 的「写临时文件 + rename」换的是 inode —— 原文件的权限位、属主、
    ACL、扩展属性全部丢失（0755 脚本保存后变 0644、root 拥有的文件变成
    登录用户），这是会真实改动远程主机状态的问题；
  · 目标若是符号链接，rename 会把链接本身换成普通文件（断链）；
  · 临时文件只在本请求的异常路径里清理，进程被杀/SFTP 中断就永久残留。

本模块用一条 exec 通道命令完成全部动作（远端 shell 自己动手）：
  1. readlink -f 解析软链 → 写**真实路径**，不断链；
  2. 写同目录临时文件（$$ 命名 + trap 兜底清理，进程被杀也会收掉）；
  3. 用 stat/chmod/chown 把原文件的 mode 与属主还原到临时文件；
  4. mv -f 原子替换（同一文件系统内）。
载荷（base64）走 exec 通道的 **stdin**，不进命令行、不进远端 history。

对远程主机的影响：只写用户指定的那个文件；不装 agent、不改 rc、不留备份；
唯一的额外痕迹是替换瞬间的同目录临时文件（成功/失败都会被 trap 删除）。

协议：命令把结果打到 stdout，用前缀标记区分（stderr 已合并）：
  MOCK_OK <size>:<mtime>        成功
  MOCK_CONFLICT <cur|missing>   mtime 与期望不符 / 文件已不存在
  MOCK_ERR <code>               no_cwd / write_failed / replace_failed
退出码：0 成功，9 冲突，2 路径无法解析，3 写临时文件失败，4 替换失败。

Python 3.7 兼容：无 PEP 604 / 3.8+ API。
"""
import shlex

MARK_OK = "MOCK_OK"
MARK_CONFLICT = "MOCK_CONFLICT"
MARK_ERR = "MOCK_ERR"

EXIT_OK = 0
EXIT_NO_CWD = 2
EXIT_WRITE = 3
EXIT_REPLACE = 4
EXIT_CONFLICT = 9


def build_write_command(path, expect_mtime=None, sudo=False):
    """生成写回脚本（POSIX sh）。path 为终端里点选的原始路径（已过
    validate_token：不含控制字符），expect_mtime 为打开时读到的 mtime
    （None = 不做冲突检测）。sudo=True 时整段用 `sudo -n sh -c` 执行
    （仅在会话已提权、且普通身份写入失败后由调用方尝试一次）。

    路径一律 shlex.quote；`~` 由脚本自己用 $HOME 展开（不能交给 shell
    展开，否则必须放弃引用 → 注入风险）。
    """
    q = shlex.quote(path or "")
    expect = "" if expect_mtime is None else shlex.quote(str(int(expect_mtime)))
    parts = [
        "p=" + q + ";",
        # ~ 展开（不 eval，安全）
        'case "$p" in "~") p="$HOME";; "~/"*) p="$HOME/${p#~/}";; esac;',
        # 必须是绝对路径：exec 通道的 CWD 是家目录，相对路径无法可靠解析
        'case "$p" in /*) :;; *) echo "' + MARK_ERR + ' no_cwd"; exit '
        + str(EXIT_NO_CWD) + ';; esac;',
        # 解析软链：写真实路径，替换时不碰链接本身
        'rp=$(readlink -f "$p" 2>/dev/null) || rp="";',
        '[ -n "$rp" ] || rp="$p";',
        # 冲突检测：文件必须存在，且 mtime 与打开时一致
        'cur="";',
        'if [ -e "$rp" ]; then cur=$(stat -c %Y "$rp" 2>/dev/null '
        '|| stat -f %m "$rp" 2>/dev/null || echo ""); fi;',
        'if [ -z "$cur" ]; then echo "' + MARK_CONFLICT + ' missing"; exit '
        + str(EXIT_CONFLICT) + '; fi;',
        'if [ -n "' + expect + '" ] && [ "$cur" != "' + expect
        + '" ]; then echo "' + MARK_CONFLICT + ' $cur"; exit '
        + str(EXIT_CONFLICT) + '; fi;',
        # 临时文件 + trap 兜底清理（成功 mv 后 rm -f 是空操作）
        't="$rp.mocktmp.$$";',
        "trap 'rm -f \"$t\"' EXIT INT TERM;",
        'base64 -d > "$t" 2>/dev/null || { echo "' + MARK_ERR
        + ' write_failed"; exit ' + str(EXIT_WRITE) + '; };',
        # 还原原文件属性（GNU stat 优先，BSD/busybox 回落；失败不阻断）
        'm=$(stat -c %a "$rp" 2>/dev/null || stat -f %Lp "$rp" 2>/dev/null '
        '|| echo "");',
        '[ -n "$m" ] && chmod "$m" "$t" 2>/dev/null;',
        'o=$(stat -c %u:%g "$rp" 2>/dev/null || stat -f %u:%g "$rp" 2>/dev/null '
        '|| echo "");',
        '[ -n "$o" ] && chown "$o" "$t" 2>/dev/null;',
        'mv -f "$t" "$rp" 2>/dev/null || { echo "' + MARK_ERR
        + ' replace_failed"; exit ' + str(EXIT_REPLACE) + '; };',
        'meta=$(stat -c %s:%Y "$rp" 2>/dev/null || stat -f %z:%m "$rp" '
        '2>/dev/null || echo "");',
        'echo "' + MARK_OK + ' $meta"',
    ]
    script = " ".join(parts)
    if sudo:
        return "sudo -n sh -c " + shlex.quote(script)
    return script


def parse_write_output(out, status=None):
    """解析写回命令输出 → dict。

    成功：{"ok": True, "size": int, "mtime": int}
    失败：{"ok": False, "code": str, "detail": str, "current": int|None}
    code ∈ {"conflict", "no_cwd", "write_failed", "replace_failed", "exec"}
    """
    text = (out or b"").decode("utf-8", "replace")
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(MARK_OK):
            meta = line[len(MARK_OK):].strip()
            size, mtime = 0, 0
            if ":" in meta:
                a, _, b = meta.partition(":")
                try:
                    size = int(a)
                except ValueError:
                    size = 0
                try:
                    mtime = int(b)
                except ValueError:
                    mtime = 0
            return {"ok": True, "size": size, "mtime": mtime}
        if line.startswith(MARK_CONFLICT):
            cur = line[len(MARK_CONFLICT):].strip()
            current = None
            if cur and cur != "missing":
                try:
                    current = int(cur)
                except ValueError:
                    current = None
            return {"ok": False, "code": "conflict",
                    "detail": "missing" if cur == "missing" else cur,
                    "current": current}
        if line.startswith(MARK_ERR):
            code = line[len(MARK_ERR):].strip() or "exec"
            return {"ok": False, "code": code, "detail": code, "current": None}
    # 没有任何标记：命令没跑起来（sudo 要密码 / 工具缺失 / 通道异常）
    tail = text.strip().replace("\n", " ")[:200]
    return {"ok": False, "code": "exec",
            "detail": tail or ("exit=%s" % status), "current": None}
