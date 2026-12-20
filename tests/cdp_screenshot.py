# -*- coding: utf-8 -*-
"""Edge headless CDP 截图：日/夜双模式验证 TestPanel + Monaco 主题。

用法: python tests/cdp_screenshot.py <token_json_path> <output_dir>
"""
import base64
import json
import os
import subprocess
import sys
import time

import websocket  # websocket-client

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PORT = 9222
BASE = "http://127.0.0.1:5001/mock/mock_server"


def start_edge(user_data):
    proc = subprocess.Popen([
        EDGE,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        f"--remote-debugging-port={PORT}",
        "--remote-allow-origins=*",
        f"--user-data-dir={user_data}",
        "--window-size=1440,900",
        "--force-device-scale-factor=1",
        "about:blank",
    ])
    time.sleep(4)
    return proc


def get_ws_url():
    import urllib.request
    resp = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json")
    targets = json.loads(resp.read())
    for t in targets:
        if t.get("type") == "page":
            return t["webSocketDebuggerUrl"]
    return targets[0]["webSocketDebuggerUrl"]


class CDP:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(
            ws_url, timeout=30,
            suppress_origin=True,
        )
        self._id = 0

    def send(self, method, params=None):
        self._id += 1
        msg = {"id": self._id, "method": method, "params": params or {}}
        self.ws.send(json.dumps(msg))
        while True:
            resp = json.loads(self.ws.recv())
            if resp.get("id") == self._id:
                return resp.get("result", {})
            # event — skip

    def navigate(self, url):
        self.send("Page.navigate", {"url": url})
        time.sleep(5)

    def eval_js(self, expr):
        r = self.send("Runtime.evaluate", {
            "expression": expr,
            "awaitPromise": True,
            "returnByValue": True,
        })
        return r.get("result", {}).get("value")

    def screenshot(self, path):
        r = self.send("Page.captureScreenshot", {"format": "png"})
        data = base64.b64decode(r["data"])
        with open(path, "wb") as f:
            f.write(data)
        print("saved:", path)

    def close(self):
        self.ws.close()


def main():
    token_path = sys.argv[1]
    out_dir = sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)

    with open(token_path) as f:
        token = json.load(f)["token"]

    user_data = os.path.join(os.environ.get("TEMP", "/tmp"), f"edge_cdp_{int(time.time())}")
    edge_proc = start_edge(user_data)
    ws_url = get_ws_url()
    print("CDP connected:", ws_url)
    cdp = CDP(ws_url)

    try:
        # 1. 先导航到应用域，再注入 token（localStorage 按域隔离）
        cdp.send("Page.enable")
        cdp.navigate(f"{BASE}/login")
        time.sleep(3)
        cdp.eval_js(f"localStorage.setItem('access_token', '{token}')")

        # 2. 导航到新建规则页（含编辑器）
        cdp.navigate(f"{BASE}/rules/create")
        time.sleep(3)
        # 确认页面加载
        title = cdp.eval_js("document.title || location.pathname")
        print("page:", title)

        # 3. 日间模式截图（新建规则页含 Monaco）
        # 确保日间：点主题切换按钮直到 light
        cdp.eval_js("""
          (() => {
            const html = document.documentElement;
            const isDark = html.getAttribute('data-theme') === 'dark';
            if (isDark) { document.querySelector('.theme-switch')?.click(); }
          })()
        """)
        time.sleep(1)
        cdp.screenshot(os.path.join(out_dir, "light-ruleedit.png"))

        # 4. 打开测试面板（找「测试」按钮）
        clicked = cdp.eval_js("""
          (() => {
            const btns = document.querySelectorAll('button');
            for (const b of btns) {
              if (b.textContent.includes('测试') && !b.textContent.includes('脚本测试')) {
                b.click();
                return true;
              }
            }
            return false;
          })()
        """)
        print("test panel clicked:", clicked)
        time.sleep(2)
        cdp.screenshot(os.path.join(out_dir, "light-testpanel.png"))

        # 5. 检查 Monaco 编辑器背景色（日间）
        editor_bg = cdp.eval_js("""
          (() => {
            const lines = document.querySelectorAll('.monaco-editor .view-lines');
            const editor = document.querySelector('.monaco-editor');
            if (!editor) return 'NO_EDITOR';
            const cs = getComputedStyle(editor);
            const inputArea = document.querySelector('.monaco-editor .inputarea');
            return JSON.stringify({
              editorBg: cs.backgroundColor,
              hasMonaco: !!editor,
              lineCount: lines.length,
            });
          })()
        """)
        print("light editor bg:", editor_bg)

        # 6. 关弹窗 → localStorage 切夜间 → reload → 重开弹窗 → 截图
        # （ThemeToggle 在 n-popover 里，n-popover 懒渲染 DOM 不可见；
        #   改用 localStorage + reload 走 useTheme 初始化链路，最可靠）
        cdp.eval_js("""
          (() => {
            const close = document.querySelector('.n-modal .n-base-close')
              || document.querySelector('.n-modal .n-card-header__close');
            if (close) close.click();
          })()
        """)
        time.sleep(1)
        cdp.eval_js("localStorage.setItem('mock_theme', 'dark'); location.reload();")
        time.sleep(6)
        theme_now = cdp.eval_js("document.documentElement.getAttribute('data-theme')")
        print("theme after reload:", theme_now)
        # 重开测试面板
        clicked2 = cdp.eval_js("""
          (() => {
            const btns = document.querySelectorAll('button');
            for (const b of btns) {
              if (b.textContent.includes('测试') && !b.textContent.includes('脚本测试')) {
                b.click();
                return true;
              }
            }
            return false;
          })()
        """)
        print("test panel re-clicked:", clicked2)
        time.sleep(2)
        cdp.screenshot(os.path.join(out_dir, "dark-testpanel.png"))

        # 7. 检查 Monaco 编辑器背景色（夜间）
        editor_bg_dark = cdp.eval_js("""
          (() => {
            const editor = document.querySelector('.monaco-editor');
            if (!editor) return 'NO_EDITOR';
            const cs = getComputedStyle(editor);
            return JSON.stringify({ editorBg: cs.backgroundColor });
          })()
        """)
        print("dark editor bg:", editor_bg_dark)

        # 8. 关弹窗，截夜间规则编辑页（看 Monaco 深色主题）
        cdp.eval_js("""
          (() => {
            const close = document.querySelector('.n-modal .n-base-close')
              || document.querySelector('.n-modal .n-card-header__close');
            if (close) close.click();
          })()
        """)
        time.sleep(1.5)
        # 滚动到编辑器区域
        cdp.eval_js("window.scrollTo(0, 500)")
        time.sleep(1.5)
        cdp.screenshot(os.path.join(out_dir, "dark-ruleedit.png"))
        dark_bg2 = cdp.eval_js("""
          (() => {
            const ed = document.querySelector('.monaco-editor');
            return ed ? getComputedStyle(ed).backgroundColor : 'NO_EDITOR';
          })()
        """)
        print("dark ruleedit editor bg:", dark_bg2)

    finally:
        cdp.close()
        edge_proc.terminate()
        try:
            edge_proc.wait(timeout=5)
        except Exception:
            edge_proc.kill()

    print("DONE")


if __name__ == "__main__":
    main()
