#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""通过 CDP 在已登录 GitHub 的浏览器里完成 OAuth 设备码授权。

配合 `git-credential-manager github login --device` 使用：
GCM 弹出设备码 → 本脚本把码填进浏览器并点下 Authorize → GCM 拿到 token
并写入本机凭据管理器（token 不会出现在任何命令行或日志里）。

用法：
    python tools/github_device_login.py --port 9224 --code D4DA52A5
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

sys.path.insert(0, __file__.rsplit("tools", 1)[0])
from core.cdp import CDPSession, _eval_js  # noqa: E402

DEVICE_URL = "https://github.com/login/device"

FILL_JS = r"""
(function () {
  var code = %s;
  var inp = document.querySelector('input#otp, input[name="code"], input[autocomplete="one-time-code"]');
  if (!inp) { return 'no-input|' + location.href; }
  var setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  setter.call(inp, code);
  inp.dispatchEvent(new Event('input', { bubbles: true }));
  inp.dispatchEvent(new Event('change', { bubbles: true }));
  var btn = document.querySelector('button[type="submit"], input[type="submit"]');
  if (!btn) { return 'filled-no-button|' + inp.value; }
  btn.disabled = false;
  btn.click();
  return 'submitted|' + inp.value;
})()
"""

STATE_JS = r"""
(function () {
  var t = (document.body && document.body.innerText || '').replace(/\s+/g, ' ');
  var btn = document.querySelector('button[name="authorize"], form[action*="authorize"] button, button[type="submit"]');
  return JSON.stringify({
    url: location.href,
    title: document.title,
    hasInput: !!document.querySelector('input#otp, input[name="code"]'),
    btn: btn ? (btn.innerText || btn.value || '').trim().slice(0, 40) : '',
    text: t.slice(0, 400)
  });
})()
"""


def browser_ws(port: int) -> str:
    with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % port, timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))["webSocketDebuggerUrl"]


def page_ws_for(port: int, target_id: str) -> str:
    with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=5) as r:
        for t in json.loads(r.read().decode("utf-8")):
            if t.get("id") == target_id:
                return t.get("webSocketDebuggerUrl") or ""
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9224, help="已登录 GitHub 的浏览器调试端口")
    ap.add_argument("--code", required=True, help="GCM 弹窗里的设备码，如 D4DA52A5")
    ap.add_argument("--timeout", type=int, default=90)
    args = ap.parse_args()

    code = args.code.replace("-", "").strip()
    print("① 连接浏览器 CDP :%d" % args.port)
    b = CDPSession(browser_ws(args.port))
    r = b.send("Target.createTarget", {"url": "about:blank"})
    tid = ((r or {}).get("result") or {}).get("targetId")
    if not tid:
        print("   ✗ 新建标签页失败:", r)
        return 1
    time.sleep(0.6)
    ws = page_ws_for(args.port, tid)
    if not ws:
        print("   ✗ 取不到新标签页 ws")
        return 1
    b.close()

    s = CDPSession(ws)
    s.send("Page.enable")
    s.send("Runtime.enable")
    print("② 打开 %s" % DEVICE_URL)
    s.send("Page.navigate", {"url": DEVICE_URL})

    # 等输入框出现
    t0 = time.time()
    while time.time() - t0 < args.timeout:
        if _eval_js(s, "!!document.querySelector('input#otp, input[name=\"code\"]')") is True:
            break
        time.sleep(0.8)
    else:
        print("   ✗ 等待输入框超时")
        s.close()
        return 1

    print("③ 填入设备码 %s 并提交" % code)
    print("   ", _eval_js(s, FILL_JS % json.dumps(code)))

    # 等授权页（可能出现 Authorize 按钮，也可能直接跳成功页）
    clicked = False
    t0 = time.time()
    state = {}
    while time.time() - t0 < args.timeout:
        raw = _eval_js(s, STATE_JS)
        try:
            state = json.loads(raw) if isinstance(raw, str) else {}
        except Exception:
            state = {}
        btn = (state.get("btn") or "").lower()
        if not clicked and "authorize" in btn:
            print("④ 点击 Authorize（%s）" % state.get("btn"))
            _eval_js(s, "var x=document.querySelector('button[name=\"authorize\"], form[action*=\"authorize\"] button, button[type=\"submit\"]'); if(x){x.click();'clicked'}else{'none'}")
            clicked = True
            time.sleep(2.5)
            continue
        text = (state.get("text") or "")
        if ("all set" in text.lower() or "congratulations" in text.lower()
                or "设备已连接" in text or "you're all set" in text.lower()):
            print("✓ 授权完成")
            print("   页面:", state.get("title"))
            print("   ", text[:160])
            s.close()
            return 0
        time.sleep(1.2)

    print("   ! 未确认到成功页，当前状态：")
    print("   ", json.dumps(state, ensure_ascii=False)[:400])
    s.close()
    return 2


if __name__ == "__main__":
    sys.exit(main())
