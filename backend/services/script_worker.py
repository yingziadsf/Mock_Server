# -*- coding: utf-8 -*-
"""脚本沙箱子进程 worker（方案 D：极简独立入口）。

由 services/script_sandbox.py 用 subprocess.Popen 启动，**绝不 import main.py**。

为什么单独一个入口文件：
  Windows / Linux 的 multiprocessing spawn 都会把「启动脚本」当作 __mp_main__
  重新 import。服务用 python main.py 启动时，每条脚本规则的每次调用都会在子进程里
  重新加载 FastAPI + 全部路由 + paramiko 等 Web 依赖（本机实测 2.3s/次）。
  改成独立 worker 后子进程只加载沙箱自身依赖，单次降到 ~0.43s（实测降 81%）。

协议（单次 stdin → 单次 stdout，二进制 UTF-8）：
  输入  {"script": str, "cfg": dict, "req": dict}
  输出  _WORKER_MAGIC + json（单行，ensure_ascii=True，纯 ASCII）
  异常  同样以 MAGIC + error result 返回，保证父进程永远能解析到结果

原则：本文件不要 import 任何 Web 层模块，也不要有启动期副作用——它的启动速度
直接就是每条脚本规则的单次调用延迟。
"""
import json
import os
import sys

# backend 根目录（本文件位于 backend/services/）
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from services.script_sandbox import (  # noqa: E402
    ERROR_TYPE_SYSTEM,
    RequestContext,
    _WORKER_MAGIC,
    _run_sync,
    _set_error,
    merge_sandbox_config,
)


def _error_result(message, detail=""):
    return _set_error({
        "success": False,
        "script_output": None,
        "response": {"status_code": 500, "headers": {}, "body": None},
        "print_output": [],
        "warning": None,
        "execution_time_ms": 0,
        "memory_peak_bytes": None,
        "abandoned": False,
        "busy": False,
    }, ERROR_TYPE_SYSTEM, message, detail=detail or None)


def _write(result):
    # ensure_ascii=True -> 纯 ASCII，规避 Windows 管道 / 终端编码差异；
    # 结果本体可能含换行（JSON 已转义），单行输出便于父进程按行定位。
    body = json.dumps(result, ensure_ascii=True, default=str)
    sys.stdout.buffer.write((_WORKER_MAGIC + body + "\n").encode("ascii"))
    sys.stdout.buffer.flush()


def main():
    raw = sys.stdin.buffer.read()
    try:
        payload = json.loads(raw.decode("utf-8"))
        req_ctx = RequestContext.from_dict(payload["req"])
        response_ctx = {"status_code": 200, "headers": {}, "body": None}
        cfg = merge_sandbox_config(payload.get("cfg"))
        result = _run_sync(payload.get("script") or "", cfg, req_ctx, response_ctx)
    except Exception as e:  # 任何异常都要变成可解析的结果，否则父进程只能判超时
        import traceback
        result = _error_result(
            "脚本执行进程发生内部异常。\n提示：请稍后重试；如持续出现请联系管理员。",
            detail="%s: %s" % (type(e).__name__, e))
        sys.stderr.write(traceback.format_exc())
    _write(result)


if __name__ == "__main__":
    main()
