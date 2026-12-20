# -*- coding: utf-8 -*-
"""tests/conftest.py：pytest 插件（可选）。
独立跑：python tests/test_xxx.py [port]
pytest 跑：pytest tests/ -v --port=5001
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))


def pytest_addoption(parser):
    parser.addoption("--port", action="store", default="5000",
                     help="server port for HTTP smoke tests")
