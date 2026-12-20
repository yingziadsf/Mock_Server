# -*- coding: utf-8 -*-
"""test_terminal_prefs：终端个人偏好按账号入库（/terminal/preferences）。

覆盖：
  1. 首次 GET：settings/ui 为 null、encodings 为空（前端据此推本地偏好）
  2. PUT 三组偏好 → GET 原样回读（settings / ui / encodings）
  3. 非法值钳制：滚动行数 / 字号 / 心跳间隔 / 字符集 / 非法会话 id
  4. 分组增量更新：只提交 ui 不影响 settings / encodings
  5. 按用户隔离：两个账号各存各的
  6. 无 terminal:use 权限 → 403

对已启动的服务（默认 127.0.0.1:5000）跑断言。
用法：python tests/test_terminal_prefs.py [port]
"""
import json
import sys
import urllib.error
import urllib.request

PORT = sys.argv[1] if len(sys.argv) > 1 else "5000"
BASE = "http://127.0.0.1:%s/mock/mock_server/api" % PORT
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  PASS:", name)
    else:
        FAILED.append("%s -> %s" % (name, detail))
        print("  FAIL:", name, "->", detail)


def purge_prefs(username):
    """直接删掉某账号的偏好行（等价于「换浏览器 + 清缓存」后的服务端空态）。

    走 sqlite 而非 HTTP：接口层故意不提供 DELETE（偏好只能被覆盖），
    测试需要一个可重复的空态起点，只能从库里清。
    """
    import os
    import sqlite3
    db = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "data", "mock.db")
    conn = sqlite3.connect(db, timeout=10)
    try:
        conn.execute(
            "DELETE FROM terminal_preferences WHERE user_id IN "
            "(SELECT id FROM users WHERE username = ?)", (username,))
        conn.commit()
    finally:
        conn.close()


def req(method, path, token=None, body=None):
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def login(username, password):
    st, d = req("POST", "/auth/login", body={"username": username, "password": password})
    return d.get("access_token"), st, d


def _user_items(token):
    st, d = req("GET", "/users?size=200", token=token)
    return (d.get("items") or []) if isinstance(d, dict) else []


def _set_direct_perms(admin_token, user_row, perms):
    return req("PUT", "/users/%s" % user_row["id"], token=admin_token,
               body={"direct_permissions": perms})


def main():
    print("=" * 60)
    print("test_terminal_prefs (port %s)" % PORT)
    print("=" * 60)

    admin_token, st, d = login("admin", "admin123")
    if not admin_token:
        print("FATAL: admin login failed:", st, d)
        sys.exit(1)

    items = _user_items(admin_token)
    admin_row = next((u for u in items if u.get("username") == "admin"), None)
    if not admin_row:
        print("FATAL: admin not found")
        sys.exit(1)

    # 授权 admin terminal:use（可重复跑；结束后收回）
    base_perms = [p for p in (admin_row.get("direct_permissions") or [])]
    if "terminal:use" not in base_perms:
        base_perms.append("terminal:use")
    st, d = _set_direct_perms(admin_token, admin_row, base_perms)
    check("grant admin terminal:use -> 200", st == 200, "got %s %s" % (st, d))

    admin_token, st, d = login("admin", "admin123")  # 权限变更后换新 token
    if not admin_token:
        print("FATAL: admin re-login failed:", st, d)
        sys.exit(1)

    # 清理残留测试用户
    for u in items:
        if u.get("username") in ("pref_a", "pref_b", "pref_noperm"):
            req("DELETE", "/users/%s" % u["id"], token=admin_token)

    # ── 0. 清掉被测账号的既有偏好行（保证「首次读取」可重复验证） ──────
    # 浏览器验收（snap-terminal-prefs.cjs）会以 admin 身份写入真实偏好，
    # 若不清理，第 1 组断言在第二次运行时必然误报。
    purge_prefs("admin")

    # ── 1. 首次读取：无记录 → 三组均为空态 ────────────────────────────
    st, d = req("GET", "/terminal/preferences", token=admin_token)
    check("GET prefs -> 200", st == 200, "got %s %s" % (st, d))
    check("fresh prefs: settings null", d.get("settings") is None, str(d.get("settings")))
    check("fresh prefs: ui null", d.get("ui") is None, str(d.get("ui")))
    check("fresh prefs: encodings empty", d.get("encodings") == {}, str(d.get("encodings")))

    # ── 2. 写入三组偏好 ───────────────────────────────────────────────
    settings = {
        "copyPasteMode": "keyboard", "keepAlive": True, "keepAliveInterval": 120,
        "scrollback": 8000, "cursorStyle": "block", "cursorBlink": False,
        "fontFamily": "jetbrains",
    }
    ui = {"panelCollapsed": True, "fontSize": 18}
    encodings = {"7": "gbk", "12": "big5"}
    st, d = req("PUT", "/terminal/preferences", token=admin_token,
                body={"settings": settings, "ui": ui, "encodings": encodings})
    check("PUT prefs -> 200", st == 200, "got %s %s" % (st, d))
    check("PUT echoes settings", d.get("settings") == settings, str(d.get("settings")))
    check("PUT echoes ui", d.get("ui") == ui, str(d.get("ui")))
    check("PUT echoes encodings", d.get("encodings") == encodings, str(d.get("encodings")))

    st, d = req("GET", "/terminal/preferences", token=admin_token)
    check("GET after PUT: settings persisted", d.get("settings") == settings, str(d.get("settings")))
    check("GET after PUT: ui persisted", d.get("ui") == ui, str(d.get("ui")))
    check("GET after PUT: encodings persisted", d.get("encodings") == encodings, str(d.get("encodings")))

    # ── 3. 非法值钳制（脏数据不入库）──────────────────────────────────
    st, d = req("PUT", "/terminal/preferences", token=admin_token, body={
        "settings": {
            "copyPasteMode": "weird", "keepAlive": 1, "keepAliveInterval": 9999,
            "scrollback": -5, "cursorStyle": "diagonal", "cursorBlink": 0,
            "fontFamily": "comic-sans",
        },
        "ui": {"panelCollapsed": 1, "fontSize": 999},
        "encodings": {"3": "gb2312", "abc": "gbk", "-1": "gbk", "9": "klingon"},
    })
    s = d.get("settings") or {}
    check("clamp copyPasteMode", s.get("copyPasteMode") == "mouse", str(s))
    check("clamp keepAlive bool", s.get("keepAlive") is True, str(s))
    check("clamp keepAliveInterval 300", s.get("keepAliveInterval") == 300, str(s))
    check("clamp scrollback 0", s.get("scrollback") == 0, str(s))
    check("clamp cursorStyle bar", s.get("cursorStyle") == "bar", str(s))
    check("clamp cursorBlink false", s.get("cursorBlink") is False, str(s))
    check("clamp fontFamily cascadia", s.get("fontFamily") == "cascadia", str(s))
    check("clamp ui.fontSize 24", (d.get("ui") or {}).get("fontSize") == 24, str(d.get("ui")))
    check("clamp ui.panelCollapsed true", (d.get("ui") or {}).get("panelCollapsed") is True, str(d.get("ui")))
    enc = d.get("encodings") or {}
    check("normalize gb2312 -> gb18030", enc.get("3") == "gb18030", str(enc))
    check("drop non-numeric session key", "abc" not in enc, str(enc))
    check("drop negative session key", "-1" not in enc, str(enc))
    check("normalize unknown encoding -> utf-8", enc.get("9") == "utf-8", str(enc))

    # ── 4. 分组增量：只提交 ui 不动 settings / encodings ───────────────
    before_settings = d.get("settings")
    before_enc = d.get("encodings")
    st, d = req("PUT", "/terminal/preferences", token=admin_token,
                body={"ui": {"panelCollapsed": False, "fontSize": 12}})
    check("partial PUT ui -> 200", st == 200, "got %s" % st)
    check("partial PUT keeps settings", d.get("settings") == before_settings, str(d.get("settings")))
    check("partial PUT keeps encodings", d.get("encodings") == before_enc, str(d.get("encodings")))
    check("partial PUT applies ui", (d.get("ui") or {}).get("fontSize") == 12, str(d.get("ui")))

    # ── 5. 按用户隔离 ─────────────────────────────────────────────────
    st, u = req("POST", "/users", token=admin_token, body={
        "username": "pref_b", "password": "prefb123", "display_name": "pref B",
        "direct_permissions": ["terminal:use"],
    })
    check("create pref_b -> 200", st == 200, "got %s %s" % (st, u))
    token_b, st, d = login("pref_b", "prefb123")
    check("pref_b login ok", bool(token_b), str(d))

    st, db = req("GET", "/terminal/preferences", token=token_b)
    check("pref_b fresh (isolated) settings null", db.get("settings") is None, str(db))
    check("pref_b fresh (isolated) encodings empty", db.get("encodings") == {}, str(db))

    req("PUT", "/terminal/preferences", token=token_b,
        body={"ui": {"panelCollapsed": True, "fontSize": 22}})
    st, da = req("GET", "/terminal/preferences", token=admin_token)
    check("admin ui unaffected by pref_b",
          (da.get("ui") or {}).get("fontSize") == 12, str(da.get("ui")))

    # ── 6. 无权限 403 ─────────────────────────────────────────────────
    st, u = req("POST", "/users", token=admin_token, body={
        "username": "pref_noperm", "password": "prefnp123",
        "display_name": "pref no perm", "direct_permissions": [],
    })
    token_np, st, d = login("pref_noperm", "prefnp123")
    st, d = req("GET", "/terminal/preferences", token=token_np)
    check("no terminal:use GET -> 403", st == 403, "got %s %s" % (st, d))
    st, d = req("PUT", "/terminal/preferences", token=token_np, body={"ui": {"fontSize": 20}})
    check("no terminal:use PUT -> 403", st == 403, "got %s %s" % (st, d))

    # ── 收尾：删测试用户 + 收回 admin terminal:use ────────────────────
    for u in _user_items(admin_token):
        if u.get("username") in ("pref_b", "pref_noperm"):
            req("DELETE", "/users/%s" % u["id"], token=admin_token)
    admin_row = next((u for u in _user_items(admin_token) if u.get("username") == "admin"), None)
    if admin_row:
        keep = [p for p in (admin_row.get("direct_permissions") or []) if p != "terminal:use"]
        _set_direct_perms(admin_token, admin_row, keep)

    print("-" * 60)
    print("%d passed, %d failed" % (len(PASSED), len(FAILED)))
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(" -", f)
        sys.exit(1)
    print("ALL TERMINAL PREFS TESTS PASSED")


if __name__ == "__main__":
    main()
