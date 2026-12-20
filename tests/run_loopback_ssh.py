# -*- coding: utf-8 -*-
"""长驻回环 SSH 服务（浏览器实测用）：固定端口 2299，root 目录固定，
带常用测试文件（hello.txt / big.log / data.zip / logo.png / conf.ini）。
用法：python tests/run_loopback_ssh.py [port] [root]
Ctrl+C 停止。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from test_terminal_files import LoopbackSSH, make_fixtures  # noqa: E402

port = int(sys.argv[1]) if len(sys.argv) > 1 else 2299
root = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    os.path.dirname(__file__), "..", ".loopback-ssh-root")
os.makedirs(root, exist_ok=True)
make_fixtures(root)
sshd = LoopbackSSH(root, port=port)
print("loopback sshd on 127.0.0.1:%d root=%s" % (sshd.port, os.path.abspath(root)))
print("user=%s pass=%s" % ("fileuser", "filepass"))
try:
    while True:
        time.sleep(3600)
except KeyboardInterrupt:
    sshd.close()
