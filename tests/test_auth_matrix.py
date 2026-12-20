# -*- coding: utf-8 -*-
"""test_auth_matrix：每个写接口 × 无权限用户 → 403（防止 S3/S6 权限回归）。
对已启动的服务（默认 127.0.0.1:5000）跑 HTTP 断言。
用法：python tests/test_auth_matrix.py [port]"""
import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:%s/mock/mock_server/api" % (sys.argv[1] if len(sys.argv) > 1 else "5000")
PASSED, FAILED = [], []


def req(method, path, token=None, body=None, raw_body=None, content_type=None):
    url = BASE + path
    data = None
    headers = {}
    if raw_body is not None:
        data = raw_body
        headers["Content-Type"] = content_type or "application/octet-stream"
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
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


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def login(username, password):
    st, d = req("POST", "/auth/login", body={"username": username, "password": password})
    return d.get("access_token"), st, d


def main():
    # ── 登录 admin（超管）────────────────────────────────────────────
    admin_token, st, d = login("admin", "admin123")
    if not admin_token:
        print("FATAL: admin login failed:", st, d)
        sys.exit(1)

    # ── 创建无权限用户 no_perm ──────────────────────────────────────
    # 先清理残留（可重复跑）
    st, users = req("GET", "/users", token=admin_token)
    if st == 200 and isinstance(users, dict):
        items = users.get("items") or users.get("users") or []
        for u in items:
            if u.get("username") == "no_perm":
                req("DELETE", "/users/%s" % u["id"], token=admin_token)

    st, d = req("POST", "/users", token=admin_token,
                body={"username": "no_perm", "password": "test123"})
    if st != 200:
        print("FATAL: create no_perm user failed:", st, d)
        sys.exit(1)
    no_perm_id = d.get("id")

    no_token, st2, d2 = login("no_perm", "test123")
    if not no_token:
        print("FATAL: no_perm login failed:", st2, d2)
        sys.exit(1)

    # ── 写接口 × 无权限 → 403 ──────────────────────────────────────
    # (name, method, path, body_or_None)
    WRITE_ENDPOINTS = [
        ("user.create",   "POST",   "/users",                  {"username": "x", "password": "test123"}),
        ("user.update",   "PUT",    "/users/%s" % no_perm_id,  {"display_name": "hacked"}),
        ("user.delete",   "DELETE", "/users/%s" % no_perm_id,  None),
        ("role.create",   "POST",   "/roles",                  {"name": "hack_role", "permissions": []}),
        ("log.clear",     "DELETE", "/logs",                   None),
        ("settings.update", "PUT",  "/settings",               {"monitor_refresh_interval": 5}),
        ("package.upload", "POST",  "/scripts/upload-package", None),  # body=raw
    ]

    for name, method, path, body in WRITE_ENDPOINTS:
        st, d = req(method, path, token=no_token, body=body)
        check("no_perm %s -> 403" % name, st == 403,
              "got %s %s" % (st, d.get("detail", "")[:80]))

    # rule 写接口：POST /rules 设计上不要求权限（S4-A 高危才拦），跳过
    # rule.update / rule.delete / rule.toggle 需要 rule:update
    st, rules = req("GET", "/rules", token=admin_token)
    rule_id = None
    if st == 200:
        items = rules if isinstance(rules, list) else rules.get("items", [])
        if items:
            rule_id = items[0].get("id")
    if rule_id is not None:
        for name, method, path, body in [
            ("rule.update", "PUT", "/rules/%s" % rule_id, {"name": "x"}),
            ("rule.delete", "DELETE", "/rules/%s" % rule_id, None),
            ("rule.toggle", "PATCH", "/rules/%s/toggle" % rule_id, None),
        ]:
            st, d = req(method, path, token=no_token, body=body)
            check("no_perm %s -> 403" % name, st == 403,
                  "got %s %s" % (st, d.get("detail", "")[:80]))

    # ── 清理 no_perm ──────────────────────────────────────────────
    req("DELETE", "/users/%s" % no_perm_id, token=admin_token)

    # ── 汇总 ──────────────────────────────────────────────────────
    for p in PASSED:
        print("  PASS", p)
    for f in FAILED:
        print("  FAIL", f)
    print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
