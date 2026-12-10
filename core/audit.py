# -*- coding: utf-8 -*-
"""环境体检：把页面里「实际读到的指纹」与 profile 配置逐项比对。

用途有两个：
1. 自检 —— 改完注入逻辑后立刻知道哪一项没生效（比盯着检测站报告猜快得多）；
2. 对外 —— 管理台/API 的「一键体检」，给出一致性得分。

只读：不导航、不改页面、不残留会话。
"""
import json
import urllib.request
from typing import TYPE_CHECKING, Dict, List, Optional

from core.cdp import CDPSession, _eval_js

if TYPE_CHECKING:
    from core.models import Profile

COLLECT_JS = r"""
(function () {
  var o = {};
  try { o.ua = navigator.userAgent; } catch (e) {}
  try { o.platform = navigator.platform; } catch (e) {}
  try { o.languages = (navigator.languages || []).slice(); } catch (e) {}
  try { o.hardwareConcurrency = navigator.hardwareConcurrency; } catch (e) {}
  try { o.deviceMemory = navigator.deviceMemory; } catch (e) {}
  try { o.webdriver = String(navigator.webdriver); } catch (e) {}
  try { o.tz = Intl.DateTimeFormat().resolvedOptions().timeZone; } catch (e) {}
  try { o.locale = Intl.DateTimeFormat().resolvedOptions().locale; } catch (e) {}
  try { o.screen = [screen.width, screen.height]; } catch (e) {}
  try { o.avail = [screen.availWidth, screen.availHeight]; } catch (e) {}
  try { o.colorDepth = screen.colorDepth; } catch (e) {}
  try { o.dpr = window.devicePixelRatio; } catch (e) {}
  try { o.outer = [outerWidth, outerHeight]; } catch (e) {}
  try { o.inner = [innerWidth, innerHeight]; } catch (e) {}
  try {
    o.touchPoints = navigator.maxTouchPoints;
    o.vendor = navigator.vendor;
  } catch (e) {}
  try {
    var c = document.createElement('canvas');
    var gl = c.getContext('webgl');
    if (gl) {
      var d = gl.getExtension('WEBGL_debug_renderer_info');
      o.glVendor = d ? gl.getParameter(d.UNMASKED_VENDOR_WEBGL) : null;
      o.glRenderer = d ? gl.getParameter(d.UNMASKED_RENDERER_WEBGL) : null;
      o.glTexture = gl.getParameter(gl.MAX_TEXTURE_SIZE);
      var pt = gl.getParameter(gl.ALIASED_POINT_SIZE_RANGE);
      o.glPoint = pt ? Array.prototype.slice.call(pt) : null;
      o.glPointIsF32 = pt instanceof Float32Array;
      var vp = gl.getParameter(gl.MAX_VIEWPORT_DIMS);
      o.glViewport = vp ? Array.prototype.slice.call(vp) : null;
    }
  } catch (e) {}
  try {
    var cv = document.createElement('canvas');
    cv.width = 240; cv.height = 60;
    var ctx = cv.getContext('2d');
    ctx.textBaseline = 'top';
    ctx.font = '14px Arial';
    ctx.fillStyle = '#f60'; ctx.fillRect(0, 0, 120, 40);
    ctx.fillStyle = '#069'; ctx.fillText('fp-audit', 2, 2);
    var d1 = cv.toDataURL(), d2 = cv.toDataURL();
    o.canvasSame = (d1 === d2);
    o.canvasLen = d1.length;
    o.canvasHash = d1.slice(-24);
  } catch (e) {}
  try {
    if (document.fonts && document.fonts.check) {
      o.fontCheckSegoe = document.fonts.check('14px "Segoe UI"');
      o.fontCheckHelvetica = document.fonts.check('14px "Helvetica"');
      o.fontCheckArial = document.fonts.check('14px "Arial"');
      o.fontCheckMissing = document.fonts.check('14px "NoSuchFontXYZ"');
    }
  } catch (e) {}
  try {
    if (navigator.userAgentData) {
      o.uaCHPlatform = navigator.userAgentData.platform;
      o.uaCHMobile = navigator.userAgentData.mobile;
      o.uaCHBrands = (navigator.userAgentData.brands || []).map(function (b) {
        return b.brand + '/' + b.version;
      }).join(', ');
    }
  } catch (e) {}
  try { o.conn = navigator.connection ? navigator.connection.effectiveType : null; } catch (e) {}
  try { o.webgpu = !!navigator.gpu; } catch (e) {}
  return JSON.stringify(o);
})()
"""


def _page_ws(port: int) -> Optional[str]:
    url = "http://127.0.0.1:%d/json/list" % port
    with urllib.request.urlopen(url, timeout=5) as r:
        targets = json.loads(r.read().decode("utf-8"))
    for t in targets:
        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
            return t["webSocketDebuggerUrl"]
    return None


def collect(port: int) -> Dict:
    """连接当前活动页读取真实指纹值。"""
    ws = _page_ws(port)
    if not ws:
        raise RuntimeError("端口 %d 上没有可用的 page target" % port)
    s = CDPSession(ws)
    try:
        s.send("Runtime.enable")
        raw = _eval_js(s, COLLECT_JS, timeout=20)
    finally:
        s.close()
    if not raw:
        raise RuntimeError("页面求值失败（可能页面正在跳转）")
    return json.loads(raw) if isinstance(raw, str) else raw


def _norm(v) -> str:
    if isinstance(v, (list, tuple)):
        return " x ".join(str(x) for x in v)
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def verify(p: "Profile", got: Dict) -> List[Dict]:
    """把采集值转成「期望 vs 实际」的检查清单。"""
    langs = [x.strip() for x in p.languages.split(",") if x.strip()]
    checks = []

    def add(item, expected, actual, ok=None):
        if ok is None:
            ok = _norm(expected) == _norm(actual)
        checks.append({
            "item": item,
            "expected": _norm(expected),
            "actual": _norm(actual),
            "ok": bool(ok),
        })

    add("User-Agent", p.user_agent, got.get("ua"))
    add("platform", p.platform, got.get("platform"))
    add("语言首选", langs[0] if langs else "", (got.get("languages") or [""])[0])
    add("时区", p.timezone, got.get("tz"))
    add("CPU 核数", int(p.hardware_concurrency), got.get("hardwareConcurrency"))
    add("设备内存", float(p.device_memory), got.get("deviceMemory"))
    add("webdriver", "undefined", got.get("webdriver"),
        ok=(got.get("webdriver") in (None, "undefined")))
    add("屏幕分辨率", [int(p.screen_width), int(p.screen_height)], got.get("screen"))
    add("色深", 24, got.get("colorDepth"))
    add("devicePixelRatio", float(p.device_scale_factor), got.get("dpr"))
    add("WebGL 厂商", p.webgl_vendor, got.get("glVendor"))
    add("WebGL 渲染器", p.webgl_renderer, got.get("glRenderer"))
    add("UA-CH 平台",
        "macOS" if "Mac" in p.platform else "Windows", got.get("uaCHPlatform"))

    # 一致性类检查（不是「等于配置」，而是「不能自相矛盾」）
    outer = got.get("outer") or [0, 0]
    add("outer 不超出 screen", "≤ %d" % int(p.screen_width), outer[0],
        ok=(outer[0] <= int(p.screen_width)))
    add("Canvas 幂等", "两次读取一致", got.get("canvasSame"),
        ok=bool(got.get("canvasSame")))
    add("字体白名单生效", "未安装字体应 check=false",
        got.get("fontCheckMissing"), ok=(got.get("fontCheckMissing") is False))
    is_mac = "Mac" in (p.platform or "")
    add("平台字体存在",
        "Helvetica" if is_mac else "Arial",
        got.get("fontCheckHelvetica") if is_mac else got.get("fontCheckArial"),
        ok=bool(got.get("fontCheckHelvetica") if is_mac else got.get("fontCheckArial")))
    # 窗口几何：伪造的屏幕很大、视口却极小，是最容易被抓的矛盾
    inner = got.get("inner") or [0, 0]
    ratio = (inner[0] / float(p.screen_width)) if p.screen_width else 0.0
    add("视口/屏幕比例合理", "0.40 ~ 1.00", "%.2f" % ratio,
        ok=(0.40 <= ratio <= 1.00))
    add("WebGPU 可用", "true", got.get("webgpu"), ok=bool(got.get("webgpu")))

    return checks


def audit(p: "Profile") -> Dict:
    got = collect(p.port)
    checks = verify(p, got)
    passed = sum(1 for c in checks if c["ok"])
    return {
        "profile": p.id,
        "port": p.port,
        "score": round(passed * 100.0 / len(checks), 1) if checks else 0.0,
        "passed": passed,
        "total": len(checks),
        "checks": checks,
        "raw": got,
    }
