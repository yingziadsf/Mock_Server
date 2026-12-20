#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立时间服务（Flask 版）—— 为 Mock_Server 提供统一的「当前时间」权威来源。

Mock_Server 通过请求本服务的 /now 接口获取权威时间；当本服务不可用时，
Mock_Server 会自动回退到其本地时间（见 backend/services/time_client.py）。

运行环境：
    需要 Python 3.7+ 与 Flask（见同目录 requirements.txt）：
        pip install flask
    或
        pip install -r requirements.txt

用法:
    python3 time_server.py               # 默认端口 9001
    python3 time_server.py 9002          # 指定端口
    TIME_SERVICE_PORT=9001 python3 time_server.py   # 或用环境变量指定端口

返回示例 (GET /now):
    {
      "status": "ok",
      "utc": "2026-09-26 09:30:00 UTC",        # UTC 时间字符串
      "utc_epoch": 1789047000,                 # UTC 绝对时间戳（秒，同 Unix 语义）
      "local": "2026-09-26 17:30:00",           # 本服务本地时区时间字符串
      "iso": "2026-09-26T17:30:00",             # 本服务本地时间 ISO 格式
      "timezone": "Asia/Shanghai",              # 本服务进程时区名（尽力而为）
    }

健康检查:
    curl http://<time-server-ip>:9001/now
"""
import calendar
import os
import sys

from datetime import datetime

from flask import Flask, jsonify

try:
    ZONE_NAME = str(datetime.now().astimezone().tzinfo) or "UTC"
except Exception:  # 某些精简系统取不到时区名
    ZONE_NAME = "UTC"

app = Flask(__name__)


@app.route("/", methods=["GET"])
@app.route("/now", methods=["GET"])
def now_payload():
    """返回当前时间。utc_epoch 用 calendar.timegm 换算，避免 naive UTC
    被 .timestamp() 当成本地时间而偏 -8 小时（与 Mock_Server core/auth 同理）。"""
    utc = datetime.utcnow()
    local = datetime.now()
    return jsonify({
        "status": "ok",
        "utc": utc.isoformat(sep=" ", timespec="seconds") + " UTC",
        "utc_epoch": calendar.timegm(utc.utctimetuple()),
        "local": local.isoformat(sep=" ", timespec="seconds"),
        "iso": local.isoformat(sep="T", timespec="seconds"),
        "timezone": ZONE_NAME,
    })


def main():
    port = int(os.getenv("TIME_SERVICE_PORT", "9001"))
    if len(sys.argv) > 1:
        port = int(sys.argv[1])
    print("时间服务已启动: http://0.0.0.0:{0}/now  (Ctrl+C 停止)".format(port),
          file=sys.stderr)
    # threaded=True 支持并发请求（默认即可）；debug 保持关闭，避免双重启动与热重载。
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()