# -*- coding: utf-8 -*-
"""公共检测站探针：对一个正在运行的环境，抓取检测站的关键判定文本。

这不是「评分工具」，而是排障工具 —— 指纹改完到底有没有用，看真实站点怎么说。

用法：
    python tools/site_probe.py --port 9233 --sites creepjs,pixelscan
"""
import argparse
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.cdp import CDPSession  # noqa: E402

SITES = {
    "creepjs": "https://abrahamjuliot.github.io/creepjs/",
    "pixelscan": "https://pixelscan.net/",
    "browserleaks": "https://browserleaks.com/canvas",
    "amiunique": "https://amiunique.org/fingerprint",
}

KEYWORDS = ["headless", "stealth", "trust score", "masking", "consistent",
            "inconsistent", "bot check", "webdriver", "detected", "unique"]


def page_ws(port: int) -> str:
    with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port,
                                timeout=5) as r:
        targets = json.loads(r.read().decode("utf-8"))
    for t in targets:
        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
            return t["webSocketDebuggerUrl"]
    raise RuntimeError("端口 %d 上没有可用的 page target" % port)


def probe(port: int, site: str, wait: float) -> dict:
    s = CDPSession(page_ws(port))
    try:
        s.send("Page.enable")
        s.send("Runtime.enable")
        s.send("Page.navigate", {"url": SITES[site]})
        time.sleep(wait)
        r = s.send("Runtime.evaluate", {
            "expression": "document.body ? document.body.innerText : ''",
            "returnByValue": True,
        }, timeout=20)
        text = (((r or {}).get("result") or {}).get("result") or {}).get("value") or ""
    finally:
        s.close()
    hits = [ln.strip() for ln in text.splitlines()
            if any(k in ln.lower() for k in KEYWORDS)]
    return {"url": SITES[site], "hits": hits[:30], "text_len": len(text)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True, help="环境的 CDP 端口")
    ap.add_argument("--sites", default="creepjs,pixelscan",
                    help="逗号分隔，可选: " + ", ".join(SITES))
    ap.add_argument("--wait", type=float, default=18.0, help="每站等待秒数")
    args = ap.parse_args()

    report = {}
    for name in [x.strip() for x in args.sites.split(",") if x.strip()]:
        if name not in SITES:
            print("跳过未知站点: %s" % name)
            continue
        print("== %s ==" % name)
        try:
            r = probe(args.port, name, args.wait)
        except Exception as e:  # noqa
            print("  失败: %s" % e)
            continue
        report[name] = r
        for line in r["hits"]:
            print("  " + line[:150])
    print(json.dumps(report, ensure_ascii=False, indent=2)[:2000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
