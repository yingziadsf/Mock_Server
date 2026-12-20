# -*- coding: utf-8 -*-
"""P0 安全修复冒烟：S3 权限门槛 / S6 提权防护 / S9 强制改密。
对已启动的服务（默认 127.0.0.1:5000）跑 HTTP 断言。"""
import json
import sys
import time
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
    # ── 登录 admin ───────────────────────────────────────────────
    tok_admin, st, d = login("admin", "admin123")
    check("login-admin", st == 200 and tok_admin, "st=%s %s" % (st, d))
    if not tok_admin:
        return
    check("S9-login-must-change-flag", "must_change_password" in d,
          "login resp keys: %s" % list(d))

    st, me = req("GET", "/auth/me", tok_admin)
    check("S9-me-must-change-flag", st == 200 and "must_change_password" in me, str(me)[:200])

    # ── 建测试用户（先清理历史残留，支持重跑）────────────────────
    for uname in ("p0usera", "p0userb", "p0evil2"):
        st, d = req("GET", "/users?keyword=%s" % uname, tok_admin)
        for it in (d.get("items") or []):
            if it.get("username") == uname:
                req("DELETE", "/users/%s" % it["id"], tok_admin)
    st, roles = req("GET", "/roles", tok_admin)
    for it in (roles.get("items") or []):
        if (it.get("name") or "").startswith("p0-"):
            req("DELETE", "/roles/%s" % it["id"], tok_admin)
    st, uA = req("POST", "/users", tok_admin, body={
        "username": "p0usera", "password": "pass1234",
        "direct_permissions": ["user:update", "rule:update"]})
    check("create-userA", st in (200, 201), "st=%s %s" % (st, str(uA)[:200]))
    st, uB = req("POST", "/users", tok_admin, body={
        "username": "p0userb", "password": "pass1234",
        "direct_permissions": []})
    check("create-userB", st in (200, 201), "st=%s %s" % (st, str(uB)[:200]))
    if st not in (200, 201):
        return
    id_a, id_b = uA.get("id"), uB.get("id")

    tok_a, st, d = login("p0usera", "pass1234")
    check("login-userA", st == 200 and tok_a, "st=%s %s" % (st, d))
    if not tok_a:
        return

    # ── S6 验证矩阵 ─────────────────────────────────────────────
    admin_id = me["id"]
    st, d = req("PUT", "/users/%s" % admin_id, tok_a, body={"password": "hacked123"})
    check("S6-①A改admin密码→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("PUT", "/users/%s" % id_a, tok_a,
                body={"direct_permissions": ["user:delete"]})
    check("S6-②A自授user:delete→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("PUT", "/users/%s" % id_a, tok_a, body={"role_ids": []})
    check("S6-②A改自己角色→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("POST", "/roles", tok_a, body={
        "name": "p0-evil-role", "permissions": ["system:manage"]})
    check("S6-③A建含system:manage角色→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("POST", "/roles", tok_a, body={
        "name": "p0-own-role", "permissions": ["user:update"]})
    check("S6-③bA建自己权限范围内角色→403(权限严格化)", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("PUT", "/users/%s" % id_b, tok_a, body={"display_name": "P0改名"})
    check("S6-④A改同级display_name→200", st == 200, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("POST", "/users", tok_a, body={
        "username": "p0evil2", "password": "pass1234",
        "direct_permissions": ["system:manage"]})
    check("S6-③cA建含system:manage用户→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("PUT", "/users/%s" % id_b, tok_admin, body={"display_name": "P0-admin改"})
    check("S6-⑤admin改名→200", st == 200, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("PUT", "/users/%s" % admin_id, tok_admin,
                body={"display_name": "超管", "password": "admin123",
                      "current_password": "admin123"})
    check("S6-⑤b admin自改密→200", st == 200, "st=%s %s" % (st, str(d)[:150]))

    # 自改密无 current_password → 403
    st, d = req("POST", "/auth/change-password", tok_admin,
                body={"current_password": "wrong-pass", "new_password": "newpass99"})
    check("S9-change-password-wrong-current→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("POST", "/auth/change-password", tok_admin,
                body={"current_password": "admin123", "new_password": "admin123"})
    check("S9-change-password-same→422", st == 422, "st=%s %s" % (st, str(d)[:150]))

    # ── S3 权限门槛 ─────────────────────────────────────────────
    st, d = req("PUT", "/settings", tok_a, body={"monitor_refresh_interval": 5})
    check("S3-A写settings→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("GET", "/settings", tok_a)
    check("S3-A读settings→200但无敏感键",
          st == 200 and "time_service_url" not in d and "monitor_refresh_interval" in d,
          "st=%s keys=%s" % (st, list(d)[:8]))

    st, d = req("GET", "/settings", tok_admin)
    check("S3-admin读settings含敏感键",
          st == 200 and "time_service_url" in d, "st=%s keys=%s" % (st, list(d)[:8]))

    st, d = req("PUT", "/settings", tok_admin, body={"monitor_refresh_interval": 5})
    check("S3-admin写settings→200", st == 200, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("POST", "/scripts/upload-package", tok_a,
                raw_body=b"print(1)\n", content_type="text/plain")
    check("S3-A传包→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("GET", "/scripts/packages", tok_a)
    check("S3-A读包列表→200（rule:update OR）", st == 200, "st=%s %s" % (st, str(d)[:150]))

    tok_b, _, _ = login("p0userb", "pass1234")
    st, d = req("GET", "/scripts/packages", tok_b)
    check("S3-B无权限读包列表→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("GET", "/scripts/sandbox-info", tok_b)
    check("S3-B登录可读sandbox-info", st == 200, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("POST", "/scripts/test", tok_b,
                body={"script_content": "def handle(request):\n    return {}\n",
                      "sandbox_config": {"allow_import": False}})
    check("S3-B试跑脚本→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("POST", "/scripts/test", tok_a,
                body={"script_content": "def handle(request):\n    return {}\n",
                      "sandbox_config": {"allow_import": False}})
    check("S3-A试跑脚本→200（rule:update）", st == 200, "st=%s %s" % (st, str(d)[:150]))

    st, d = req("DELETE", "/scripts/package/no-such.whl", tok_a)
    check("S3-A删包→403", st == 403, "st=%s %s" % (st, str(d)[:150]))

    print("PASSED: %d" % len(PASSED))
    for n in PASSED:
        print("  [PASS] %s" % n)
    print("FAILED: %d" % len(FAILED))
    for n in FAILED:
        print("  [FAIL] %s" % n)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
    # main() 正常路径以 sys.exit 结束；能走到这里说明关键前置失败后提前 return
    # （如登录失败），必须以非 0 退出，否则 run_all 会把「没跑到断言」误判为通过
    sys.exit(1)
