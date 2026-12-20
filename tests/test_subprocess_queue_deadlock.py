# -*- coding: utf-8 -*-
"""回归：子进程队列死锁——大 print_output 不得超时。

背景：_execute_script_subprocess 旧写法先 proc.join(timeout) 再
queue.get，结果（含 print_output）超过管道缓冲区时 feeder 线程阻塞
写管道、子进程退不出去（退出前 join feeder），父子互相等死到超时。
修复：轮询 get 排水后再 join。
"""
import sys
import time
sys.path.insert(0, r"D:\Mock_Server\backend")

PASS = 0
FAIL = 0

def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("ok - %s" % name)
    else:
        FAIL += 1
        print("FAIL - %s  %s" % (name, detail))


def main():
    from services.script_sandbox import (
        _execute_script_subprocess, build_request_context, merge_sandbox_config,
    )

    cfg = merge_sandbox_config({
        "allow_import": True, "import_mode": "stdlib",
        "allow_network": True, "timeout": 10,
    })

    # 大 body：URL 解码后 ~200KB，print 后进 print_output，
    # 修复前序列化进 multiprocessing.Queue 必触发管道死锁超时。
    big_val = 'T' * 200000
    body = 'data=%7B%22transactionID%22%3A%22' + big_val + '%22%7D'
    script = (
        'from urllib.parse import unquote\n'
        'import json\n'
        'def handle(request):\n'
        '    decoded = unquote(request.body)\n'
        '    print(decoded)\n'
        '    value = decoded.split("=", 1)[1]\n'
        '    data = json.loads(value)\n'
        '    return {"request": data.get("transactionID")}\n'
    )

    ctx = build_request_context("POST", "/api/test", {}, {}, body, "127.0.0.1")

    t0 = time.perf_counter()
    r = _execute_script_subprocess(script, cfg, ctx)
    dt = time.perf_counter() - t0

    check("大print子进程不超时(≤5s)",
          dt < 5.0, "dt=%.2fs err=%s" % (dt, (r.get("error") or "")[:100]))
    check("大print执行成功",
          r.get("success") is True,
          "err=%s" % (r.get("error") or "")[:150])
    po = r.get("print_output") or []
    po_len = sum(len(str(x)) for x in po)
    check("print_output完整回收(≥200KB)",
          po_len >= 200000, "print_bytes=%d" % po_len)
    check("脚本变量输出正确",
          r.get("script_output", {}).get("request") == big_val,
          "script_output=%s" % str(r.get("script_output"))[:80])

    # 小 print 回归：不应受影响
    small_body = 'data=%7B%22transactionID%22%3A%22T1%22%7D'
    small_script = (
        'from urllib.parse import unquote\n'
        'import json\n'
        'def handle(request):\n'
        '    decoded = unquote(request.body)\n'
        '    print(decoded)\n'
        '    value = decoded.split("=", 1)[1]\n'
        '    data = json.loads(value)\n'
        '    tid = data.get("transactionID")\n'
        '    print(tid)\n'
        '    return {"request": tid}\n'
    )
    ctx2 = build_request_context("POST", "/api/test", {}, {}, small_body, "127.0.0.1")
    t1 = time.perf_counter()
    r2 = _execute_script_subprocess(small_script, cfg, ctx2)
    dt2 = time.perf_counter() - t1

    check("小print子进程正常(≤5s)", dt2 < 5.0, "dt=%.2fs" % dt2)
    check("小print执行成功", r2.get("success") is True,
          "err=%s" % (r2.get("error") or "")[:100])
    po2 = r2.get("print_output") or []
    check("小print输出2行", len(po2) == 2, "len=%d" % len(po2))

    print("\n%d/%d passed" % (PASS, PASS + FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
