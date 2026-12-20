# -*- coding: utf-8 -*-
"""复现：为什么加 print 之后脚本执行超时。

分别走三条执行路径（_run_sync 直跑 / execute_script 线程池 /
_execute_script_subprocess 子进程），对照含 print 与不含 print。
"""
import sys
import time
sys.path.insert(0, r"D:\Mock_Server\backend")

from services.script_sandbox import (
    _run_sync, execute_script, _execute_script_subprocess,
    merge_sandbox_config, build_request_context,
)

BODY = 'data=%7B%22transactionID%22%3A%22T123456789%22%7D'

SCRIPT_WITH_PRINT = '''from urllib.parse import unquote
import json
def handle(request):
    decoded = unquote(request.body)
    print(decoded)
    value = decoded.split("=", 1)[1]
    data = json.loads(value)
    transactionID = data.get("transactionID")
    print(transactionID)
    return {"request": transactionID}
'''

SCRIPT_NO_PRINT = '''from urllib.parse import unquote
import json
def handle(request):
    decoded = unquote(request.body)
    value = decoded.split("=", 1)[1]
    data = json.loads(value)
    transactionID = data.get("transactionID")
    return {"request": transactionID}
'''

# 大 body 版：验证队列管道缓冲区死锁假说
BIG_JSON = '{"transactionID":"' + 'T' * 200000 + '"}'
BIG_BODY = 'data=' + BIG_JSON.replace('"', '%22').replace('{', '%7B').replace('}', '%7D')
SCRIPT_BIG_PRINT = '''from urllib.parse import unquote
import json
def handle(request):
    decoded = unquote(request.body)
    print(decoded)
    value = decoded.split("=", 1)[1]
    data = json.loads(value)
    return {"ok": 1}
'''

def run(label, fn):
    t0 = time.perf_counter()
    try:
        r = fn()
        dt = time.perf_counter() - t0
        ok = r.get("success")
        err = (r.get("error") or "")[:120]
        po = r.get("print_output") or []
        po_len = sum(len(str(x)) for x in po)
        print("%-46s %7.2fs  success=%s  print_bytes=%d  err=%s"
              % (label, dt, ok, po_len, err))
        return dt, ok, err
    except Exception as e:
        dt = time.perf_counter() - t0
        print("%-46s %7.2fs  EXC=%s: %s" % (label, dt, type(e).__name__, str(e)[:120]))
        return dt, False, str(e)

def mk_ctx(body):
    return build_request_context("POST", "/api/test", {}, {}, body, "127.0.0.1")

def main():
    cfg = merge_sandbox_config({
        "allow_import": True, "import_mode": "stdlib",
        "allow_network": True, "timeout": 8,
    })
    print("timeout=%s  body_len=%d  big_body_len=%d" % (cfg["timeout"], len(BODY), len(BIG_BODY)))
    print("=" * 100)

    # 1) in-process 直跑
    run("[直跑] 无print", lambda: _run_sync(SCRIPT_NO_PRINT, cfg, mk_ctx(BODY), {"status_code": 200, "headers": {}, "body": None}))
    run("[直跑] 有print", lambda: _run_sync(SCRIPT_WITH_PRINT, cfg, mk_ctx(BODY), {"status_code": 200, "headers": {}, "body": None}))

    # 2) execute_script（线程隔离）
    run("[线程池] 无print", lambda: execute_script(SCRIPT_NO_PRINT, cfg, mk_ctx(BODY)))
    run("[线程池] 有print", lambda: execute_script(SCRIPT_WITH_PRINT, cfg, mk_ctx(BODY)))

    # 3) 子进程
    run("[子进程] 无print", lambda: _execute_script_subprocess(SCRIPT_NO_PRINT, cfg, mk_ctx(BODY)))
    run("[子进程] 有print", lambda: _execute_script_subprocess(SCRIPT_WITH_PRINT, cfg, mk_ctx(BODY)))

    # 4) 大 print 输出（验证队列管道死锁假说）
    print("-" * 100)
    run("[子进程] 大print(200KB body)", lambda: _execute_script_subprocess(SCRIPT_BIG_PRINT, cfg, mk_ctx(BIG_BODY)))
    run("[直跑]   大print(200KB body)", lambda: _run_sync(SCRIPT_BIG_PRINT, cfg, mk_ctx(BIG_BODY), {"status_code": 200, "headers": {}, "body": None}))

    print("=" * 100)
    print("done")

if __name__ == "__main__":
    main()
