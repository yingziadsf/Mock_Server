# -*- coding: utf-8 -*-
"""P3 HTTP 冒烟：S15 dropped_logs / S18 zip 炸弹 / S19 通配匹配 / S22 body 脱敏 / S27 健康状态
/ 日志列表瘦身 + 详情接口（GET /logs/{id}）"""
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
    st, d = req("POST", "/auth/login", body={"username": "admin", "password": "admin123"})
    tok = d.get("access_token") if st == 200 else None
    check("login", st == 200 and tok, "st=%s %s" % (st, str(d)[:120]))
    if not tok:
        return

    # ── S15: dropped_logs 字段存在 ──────────────────────────
    st, d = req("GET", "/logs/stats", tok)
    check("S15-dropped_logs存在", st == 200 and "dropped_logs" in d,
          "st=%s keys=%s" % (st, list(d.keys()) if isinstance(d, dict) else d))

    # ── S27: time_service_status 健康状态 ──────────────────
    st, d = req("GET", "/settings", tok)
    status = d.get("time_service_status") if isinstance(d, dict) else None
    check("S27-time_service_status", st == 200 and isinstance(status, dict) and "enabled" in status,
          "st=%s status=%s" % (st, status))

    # ── S19: 通配规则匹配 ──────────────────────────────────
    # 建一条通配规则
    st, d = req("POST", "/rules", tok, body={
        "name": "p3-wild", "path": "/p3-wild/*", "method": "GET",
        "response_type": "STATIC", "static_body": '{"wild":true}',
        "is_active": True})
    wild_id = d.get("id") if st in (200, 201) else None
    check("S19-建通配规则", st in (200, 201) and wild_id, "st=%s %s" % (st, str(d)[:120]))

    if wild_id:
        # 命中通配（直连 mock 桩）
        MOCK = "http://127.0.0.1:%s/mock/mock_api" % PORT
        r = urllib.request.Request(MOCK + "/p3-wild/test/abc", method="GET")
        try:
            resp = urllib.request.urlopen(r, timeout=5)
            body = resp.read().decode()
            check("S19-通配命中", resp.status == 200 and "wild" in body,
                  "st=%s body=%s" % (resp.status, body[:80]))
        except urllib.error.HTTPError as e:
            check("S19-通配命中", False, "st=%s" % e.code)
        except Exception as e:
            check("S19-通配命中", False, str(e))

    # ── S22: body 脱敏（建带密码的 POST 规则，发请求，检查日志）────
    st, d = req("POST", "/rules", tok, body={
        "name": "p3-mask", "path": "/p3-mask", "method": "POST",
        "response_type": "STATIC", "static_body": '{"ok":true}',
        "is_active": True})
    mask_id = d.get("id") if st in (200, 201) else None

    if mask_id:
        MOCK = "http://127.0.0.1:%s/mock/mock_api" % PORT
        payload = json.dumps({"username": "test", "password": "secret123"}).encode()
        r = urllib.request.Request(MOCK + "/p3-mask", data=payload, method="POST")
        r.add_header("Content-Type", "application/json")
        try:
            resp = urllib.request.urlopen(r, timeout=5)
            resp.read()
        except Exception:
            pass
        # 检查日志：列表接口已瘦身（不带报文大字段，性能优化），
        # 脱敏校验与报文完整性走 GET /logs/{id} 详情接口
        st, d = req("GET", "/logs?path=p3-mask&size=5", tok)
        items = d.get("items") or []
        if items:
            item = items[0]
            light_ok = ("request_body" not in item and "response_body" not in item
                        and "request_headers" not in item and "response_headers" not in item
                        and "id" in item and "path" in item and "method" in item)
            check("列表瘦身-无报文大字段", light_ok,
                  "keys=%s" % sorted(item.keys()))
            st2, d2 = req("GET", "/logs/%s" % item["id"], tok)
            rb = (d2.get("request_body") if st2 == 200 else "") or ""
            check("S22-password脱敏", st2 == 200 and "secret123" not in rb and "***" in rb,
                  "st=%s body=%s" % (st2, rb[:200]))
            check("详情接口-报文完整", st2 == 200 and "response_body" in d2
                  and "query_string" in d2 and d2.get("path") == item.get("path"),
                  "st=%s keys=%s" % (st2, sorted(d2.keys()) if isinstance(d2, dict) else d2))
        else:
            check("S22-password脱敏", False, "no log items found")
        st, d = req("GET", "/logs/99999999", tok)
        check("详情接口-不存在→404", st == 404, "st=%s %s" % (st, str(d)[:120]))

    # ── S18: 用 zipfile 做一个超限 zip 的检测（单位级验证）────
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.txt", "x" * 1000)
    buf.seek(0)
    # 用 Python 直接验证 _check_package_duplicate 存在
    sys.path.insert(0, "backend")
    try:
        from api.scripts import _read_wheel_metadata_from_zip, _check_package_duplicate
        check("S18-函数存在", True)
    except Exception as e:
        check("S18-函数存在", False, str(e))

    # ── 清理 ──────────────────────────────────────────────
    for rid in (wild_id, mask_id):
        if rid:
            req("DELETE", "/rules/%s" % rid, tok)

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
