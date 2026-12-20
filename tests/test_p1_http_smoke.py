# -*- coding: utf-8 -*-
"""P1 可用性冒烟：S5 事件循环不阻塞 / S7 超时语义 / S11 body 限制 / S20 登录限流。"""
import json
import sys
import threading
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:%s/mock/mock_server/api" % (sys.argv[1] if len(sys.argv) > 1 else "5000")
PASSED, FAILED = [], []


def req(method, path, token=None, body=None, timeout=30):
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
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def raw_req(method, path, raw, content_type, timeout=15):
    # path 为站点根下完整路径（如 /mock/mock_api/x）
    host = BASE.split("/mock/")[0]
    url = host + path
    r = urllib.request.Request(url, data=raw, method=method,
                               headers={"Content-Type": content_type})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read()[:200]
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:200]
    except Exception as e:
        return 0, str(e).encode()


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def main():
    # ── S20 登录限流 ─────────────────────────────────────────────
    # 用独立用户名，避免污染 admin
    for i in range(6):
        st, d = req("POST", "/auth/login",
                    body={"username": "rate-limit-probe", "password": "wrong%d" % i})
    check("S20-5次失败后锁→429", st == 429, "st=%s %s" % (st, str(d)[:120]))

    st, d = req("POST", "/auth/login",
                body={"username": "admin", "password": "admin123"})
    tok_admin = d.get("access_token")
    check("login-admin", st == 200 and tok_admin, "st=%s %s" % (st, str(d)[:120]))
    if not tok_admin:
        return

    # ── S7 指标字段 ──────────────────────────────────────────────
    st, d = req("GET", "/logs/stats", tok_admin)
    check("S7-stats含脚本指标",
          st == 200 and "active_scripts" in d and "timeout_total" in d,
          "st=%s keys=%s" % (st, list(d)[:10]))

    # ── S5：慢脚本期间事件循环不卡（/logs/stats 必须快速返回）─────
    slow = {
        "script_content": "import time\ndef handle(request):\n    time.sleep(3)\n    return {}\n",
        "sandbox_config": {"allow_import": True, "import_mode": "whitelist",
                           "allow_thread_isolation": True, "timeout": 10},
        "body": "{}",
    }
    results = {}

    def fire_slow():
        results["slow"] = req("POST", "/scripts/test", tok_admin, body=slow, timeout=30)

    t = threading.Thread(target=fire_slow)
    t.start()
    time.sleep(0.3)  # 等慢脚本进入执行
    t0 = time.time()
    st, d = req("GET", "/logs/stats", tok_admin, timeout=5)
    elapsed = time.time() - t0
    check("S5-慢脚本期间stats<200ms", st == 200 and elapsed < 0.2,
          "st=%s elapsed=%.3fs" % (st, elapsed))
    t.join()
    check("S5-慢脚本本身执行完", results.get("slow", (0, {}))[0] == 200,
          str(results.get("slow"))[:150])

    # ── S7 超时语义 ──────────────────────────────────────────────
    timeout_script = {
        "script_content": "import time\ndef handle(request):\n    time.sleep(8)\n    return {}\n",
        "sandbox_config": {"allow_import": True, "import_mode": "whitelist",
                           "allow_thread_isolation": True, "timeout": 2},
        "body": "{}",
    }
    st, d = req("POST", "/scripts/test", tok_admin, body=timeout_script, timeout=30)
    err = (d.get("error") or "")
    # P4 子进程池：超时 kill() 真终止 → 「进程已被强制终止」（准确语义）；
    # spawn 失败回退线程池 → 「已停止等待结果（脚本可能仍在后台执行）」。
    # 两种均为合法超时文案；「已强制终止」裸措辞（不带进程/后台说明）才是旧问题。
    timeout_msg_ok = ("进程已被强制终止" in err) or ("后台执行" in err)
    check("S7-超时文案语义准确",
          st == 200 and d.get("success") is False and timeout_msg_ok,
          "st=%s err=%s" % (st, err[:150]))

    st, d = req("GET", "/logs/stats", tok_admin)
    check("S7-timeout_total递增", st == 200 and d.get("timeout_total", 0) >= 1,
          "stats=%s" % d)

    # ── S11 body 限制（直连 mock 桩路径，无需鉴权）────────────────
    st, d = raw_req("POST", "/mock/mock_api/s11-probe", b"x" * 2048, "text/plain")
    # 未匹配规则应 404（说明 body 读完了）；超大才 413
    check("S11-正常body走完→404未匹配", st == 404, "st=%s %s" % (st, d[:80]))

    big = b"x" * (11 * 1024 * 1024)
    st, d = raw_req("POST", "/mock/mock_api/s11-probe", big, "text/plain")
    # 服务端读满 10MB 即回 413 并断流；客户端仍在写大 body 时 Windows 会收到
    # WinError 10054（对端重置）而非 413 状态行 —— 两者都证明超大 body 被拒。
    msg = d.decode("utf-8", errors="replace") if isinstance(d, bytes) else str(d)
    rejected = st == 413 or (st == 0 and ("10054" in msg or "10053" in msg
                                          or "Connection" in msg))
    check("S11-11MB body→413", rejected, "st=%s %s" % (st, msg[:80]))

    # 非法 Content-Length：手工构造
    host = BASE.split("/mock/")[0]
    url = host + "/mock/mock_api/s11-probe"
    r = urllib.request.Request(url, data=b"abc", method="POST",
                               headers={"Content-Type": "text/plain",
                                        "Content-Length": "not-a-number"})
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            st = resp.status
    except urllib.error.HTTPError as e:
        st = e.code
    except Exception:
        st = 0
    check("S11-非法Content-Length→400", st == 400, "st=%s" % st)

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
