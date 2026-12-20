# -*- coding: utf-8 -*-
"""test_concurrent_rules：并发同路径创建只成一（S13 部分唯一索引回归）。
用线程池并发 POST /rules，同一 path 只允许一个 200。
对已启动的服务（默认 127.0.0.1:5000）跑 HTTP 断言。
用法：python tests/test_concurrent_rules.py [port]"""
import json
import sys
import threading
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:%s/mock/mock_server/api" % (sys.argv[1] if len(sys.argv) > 1 else "5000")
PASSED, FAILED = [], []
CONCURRENCY = 5


def req(method, path, token=None, body=None):
    url = BASE + path
    data = None
    headers = {}
    if body is not None:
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
    admin_token, st, d = login("admin", "admin123")
    if not admin_token:
        print("FATAL: admin login failed:", st, d)
        sys.exit(1)

    # ── 清理同名残留规则（可重复跑）────────────────────────────────
    test_path = "/test/concurrent-unique-path"
    st, rules = req("GET", "/rules", token=admin_token)
    if st == 200:
        items = rules if isinstance(rules, list) else rules.get("items", [])
        for r in items:
            if r.get("path") == test_path:
                req("DELETE", "/rules/%s" % r["id"], token=admin_token)

    # ── 并发创建同路径规则 ─────────────────────────────────────────
    results = [None] * CONCURRENCY

    def create(i):
        st, d = req("POST", "/rules", token=admin_token,
                    body={"name": "concurrent-test-%d" % i,
                          "path": test_path,
                          "method": "GET",
                          "response_type": "STATIC",
                          "static_body": "{}",
                          "is_active": True})
        results[i] = (st, d)

    threads = [threading.Thread(target=create, args=(i,)) for i in range(CONCURRENCY)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    ok_count = sum(1 for st, _ in results if st == 200)
    conflict_count = sum(1 for st, _ in results if st in (409, 422))

    check("concurrent same-path: only 1 succeeds", ok_count == 1,
          "ok=%d conflict=%d results=%s" % (ok_count, conflict_count,
            [(st, d.get("detail", "")[:40]) for st, d in results]))
    check("concurrent same-path: rest get 409/422", conflict_count == CONCURRENCY - 1,
          "ok=%d conflict=%d" % (ok_count, conflict_count))

    # ── 清理 ──────────────────────────────────────────────────────
    st, rules = req("GET", "/rules", token=admin_token)
    if st == 200:
        items = rules if isinstance(rules, list) else rules.get("items", [])
        for r in items:
            if r.get("path") == test_path:
                req("DELETE", "/rules/%s" % r["id"], token=admin_token)

    # ── 汇总 ──────────────────────────────────────────────────────
    for p in PASSED:
        print("  PASS", p)
    for f in FAILED:
        print("  FAIL", f)
    print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
