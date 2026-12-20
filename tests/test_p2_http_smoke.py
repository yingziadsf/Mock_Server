# -*- coding: utf-8 -*-
"""P2 HTTP 冒烟：S4-A 能力门 / S8 逃逸 / S13 路径唯一 / S17 时间过滤 / S21 chaos 校验"""
import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:{}/mock/mock_server/api"
PORT = sys.argv[1] if len(sys.argv) > 1 else "5001"
BASE = BASE.format(PORT)

PASSED = []
FAILED = []


def req(method, path, token=None, body=None):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("Authorization", "Bearer %s" % token)
    try:
        resp = urllib.request.urlopen(r, timeout=10)
        return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read().decode())
        except Exception:
            d = {}
        return e.code, d
    except Exception as e:
        return 0, str(e)


def check(name, ok, detail=""):
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def main():
    # ── 登录 ───────────────────────────────────────────────────
    st, d = req("POST", "/auth/login", body={"username": "admin", "password": "admin123"})
    tok_admin = d.get("access_token") if st == 200 else None
    check("login-admin", st == 200 and tok_admin, "st=%s %s" % (st, str(d)[:120]))
    if not tok_admin:
        return

    # 建测试用户（无任何权限的普通用户）
    for uname in ("p2nouser", "p2power"):
        st, dd = req("GET", "/users?keyword=%s" % uname, tok_admin)
        for it in (dd.get("items") or []):
            if it.get("username") == uname:
                req("DELETE", "/users/%s" % it["id"], tok_admin)

    st, _ = req("POST", "/users", tok_admin, body={
        "username": "p2nouser", "password": "pass1234"})
    check("create-p2nouser", st in (200, 201), "st=%s" % st)

    st, _ = req("POST", "/users", tok_admin, body={
        "username": "p2power", "password": "pass1234",
        "direct_permissions": ["rule:update"]})
    check("create-p2power", st in (200, 201), "st=%s" % st)

    st, d = req("POST", "/auth/login", body={"username": "p2nouser", "password": "pass1234"})
    tok_nouser = d.get("access_token") if st == 200 else None
    st, d = req("POST", "/auth/login", body={"username": "p2power", "password": "pass1234"})
    tok_power = d.get("access_token") if st == 200 else None
    check("login-testusers", tok_nouser and tok_power, "nouser=%s power=%s" % (bool(tok_nouser), bool(tok_power)))
    if not tok_nouser or not tok_power:
        return

    # ── S4-A 沙箱高危能力门 ────────────────────────────────────
    high_risk_payload = {
        "name": "p2-high-risk", "path": "/p2-high-risk", "method": "GET",
        "response_type": "SCRIPT", "script_content": "def handle(request):\n    return {}",
        "sandbox_config": {"allow_filesystem": True, "fs_allowed_dir": "/tmp"},
        "is_active": False,
    }
    st, d = req("POST", "/rules", tok_nouser, body=high_risk_payload)
    check("S4-A-无权限建高危→403", st == 403, "st=%s %s" % (st, str(d)[:120]))

    st, d = req("POST", "/rules", tok_power, body=high_risk_payload)
    rule_hr_id = d.get("id") if st in (200, 201) else None
    check("S4-A-有rule:update建高危→201", st in (200, 201) and rule_hr_id, "st=%s %s" % (st, str(d)[:120]))

    net_payload = dict(high_risk_payload, name="p2-net", path="/p2-net",
                       sandbox_config={"allow_network": True})
    st, d = req("POST", "/rules", tok_nouser, body=net_payload)
    check("S4-A-无权限建网络→403", st == 403, "st=%s" % st)

    eval_payload = dict(high_risk_payload, name="p2-eval", path="/p2-eval",
                        sandbox_config={"allow_blacklist_functions": True})
    st, d = req("POST", "/rules", tok_nouser, body=eval_payload)
    check("S4-A-无权限建eval→403", st == 403, "st=%s" % st)

    imp_payload = dict(high_risk_payload, name="p2-imp", path="/p2-imp",
                       sandbox_config={"allow_import": True, "import_mode": "stdlib"})
    st, d = req("POST", "/rules", tok_nouser, body=imp_payload)
    check("S4-A-无权限建stdlib导入→403", st == 403, "st=%s" % st)

    # 纯静态规则零门槛
    static_payload = {"name": "p2-static", "path": "/p2-static", "method": "GET",
                      "response_type": "STATIC", "static_body": "{}", "is_active": False}
    st, d = req("POST", "/rules", tok_nouser, body=static_payload)
    static_id = d.get("id") if st in (200, 201) else None
    check("S4-A-无权限建静态→201", st in (200, 201) and static_id, "st=%s %s" % (st, str(d)[:120]))

    # SCRIPT 但沙箱全关（默认配置）零门槛
    safe_script = dict(high_risk_payload, name="p2-safe", path="/p2-safe",
                       sandbox_config={"allow_filesystem": False, "allow_network": False,
                                        "allow_blacklist_functions": False, "allow_import": False})
    st, d = req("POST", "/rules", tok_nouser, body=safe_script)
    safe_id = d.get("id") if st in (200, 201) else None
    check("S4-A-无权限建安全脚本→201", st in (200, 201) and safe_id, "st=%s %s" % (st, str(d)[:120]))

    # ── S13 路径冲突（启用中重复 → 409）────────────────────────
    dup_active = {"name": "p2-dup1", "path": "/p2-dup-path", "method": "GET",
                  "response_type": "STATIC", "static_body": "ok", "is_active": True}
    st, d = req("POST", "/rules", tok_admin, body=dup_active)
    dup1_id = d.get("id") if st in (200, 201) else None
    check("S13-首建→201", st in (200, 201) and dup1_id, "st=%s" % st)

    dup2 = dict(dup_active, name="p2-dup2")
    st, d = req("POST", "/rules", tok_admin, body=dup2)
    check("S13-重复路径→409", st == 409, "st=%s %s" % (st, str(d)[:120]))

    # 未启用规则同路径不冲突
    dup_inactive = dict(dup_active, name="p2-dup-off", is_active=False)
    st, d = req("POST", "/rules", tok_admin, body=dup_inactive)
    dup_off_id = d.get("id") if st in (200, 201) else None
    check("S13-未启用同路径→201", st in (200, 201) and dup_off_id, "st=%s" % st)

    # ── S17 时间过滤 ───────────────────────────────────────────
    st, d = req("GET", "/logs?start_time=not-a-date", tok_admin)
    check("S17-非法时间→422", st == 422, "st=%s %s" % (st, str(d)[:120]))

    st, d = req("GET", "/logs?start_time=2026-01-01T00:00:00Z", tok_admin)
    check("S17-Z后缀→200", st == 200, "st=%s %s" % (st, str(d)[:120]))

    st, d = req("GET", "/logs?end_time=2026-12-31", tok_admin)
    check("S17-合法日期→200", st == 200, "st=%s" % st)

    # ── S21 chaos 校验 ─────────────────────────────────────────
    bad_chaos = {"name": "p2-chaos-bad", "path": "/p2-chaos-bad", "method": "GET",
                 "response_type": "STATIC", "static_body": "ok",
                 "chaos_config": {"delay": {"enabled": True, "delay_ms": 999999}},
                 "is_active": False}
    st, d = req("POST", "/rules", tok_admin, body=bad_chaos)
    check("S21-delay_ms超限→422", st == 422, "st=%s %s" % (st, str(d)[:120]))

    bad_chaos2 = {"name": "p2-chaos-bad2", "path": "/p2-chaos-bad2", "method": "GET",
                  "response_type": "STATIC", "static_body": "ok",
                  "chaos_config": {"error": {"enabled": True, "status_code": 99}},
                  "is_active": False}
    st, d = req("POST", "/rules", tok_admin, body=bad_chaos2)
    check("S21-status_code越界→422", st == 422, "st=%s" % st)

    bad_chaos3 = {"name": "p2-chaos-bad3", "path": "/p2-chaos-bad3", "method": "GET",
                  "response_type": "STATIC", "static_body": "ok",
                  "chaos_config": {"delay": {"enabled": True, "min_ms": 500, "max_ms": 100}},
                  "is_active": False}
    st, d = req("POST", "/rules", tok_admin, body=bad_chaos3)
    check("S21-min>max→422", st == 422, "st=%s" % st)

    good_chaos = {"name": "p2-chaos-ok", "path": "/p2-chaos-ok", "method": "GET",
                  "response_type": "STATIC", "static_body": "ok",
                  "chaos_config": {"delay": {"enabled": True, "delay_ms": 100}},
                  "is_active": False}
    st, d = req("POST", "/rules", tok_admin, body=good_chaos)
    check("S21-合法chaos→201", st in (200, 201), "st=%s" % st)

    # ── 清理 ───────────────────────────────────────────────────
    for rid in (rule_hr_id, static_id, safe_id, dup1_id, dup_off_id):
        if rid:
            req("DELETE", "/rules/%s" % rid, tok_admin)
    # p2-chaos-ok
    st, d = req("GET", "/rules?keyword=p2-chaos-ok", tok_admin)
    for it in (d.get("items") or []):
        req("DELETE", "/rules/%s" % it["id"], tok_admin)
    for uname in ("p2nouser", "p2power"):
        st, d = req("GET", "/users?keyword=%s" % uname, tok_admin)
        for it in (d.get("items") or []):
            if it.get("username") == uname:
                req("DELETE", "/users/%s" % it["id"], tok_admin)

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
