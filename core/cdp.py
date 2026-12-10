# -*- coding: utf-8 -*-
"""基于 Chrome DevTools Protocol 的指纹注入。

三个关键点（都是踩过坑得到的）：
1. Page.addScriptToEvaluateOnNewDocument 注册的脚本**绑定在 CDP 会话上**，
   会话一断开脚本即被移除 → 必须为每个 page target 维持常驻会话。
2. 每条命令**必须等响应**后才能真正生效，否则命令会被丢弃。
3. Worker 是独立 JS 全局，主线程补丁进不去。必须用 Target.setAutoAttach
   在 Worker 启动前（waitForDebuggerOnStart）注入，否则 Worker 里读到真实显卡/CPU，
   与主线程伪造值自相矛盾 —— 这是检测站最爱抓的破绽。
"""
import json
import threading
import time
import urllib.request
from typing import TYPE_CHECKING, Callable, Dict, Optional

import websocket

from core.fingerprint import build_stealth_js, build_ua_metadata, _build_worker_pre

if TYPE_CHECKING:
    from core.models import Profile

WORKER_TYPES = ("worker", "service_worker", "shared_worker")


def _http_json(port: int, path: str, timeout: float = 3.0):
    url = "http://127.0.0.1:%d%s" % (port, path)
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def wait_cdp(port: int, timeout: float = 30.0) -> dict:
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        try:
            return _http_json(port, "/json/version")
        except Exception as e:  # noqa
            last = e
            time.sleep(0.4)
    raise TimeoutError("CDP 端口 %d 未就绪: %s" % (port, last))


class CDPSession:
    """带独立读线程的 CDP 会话，支持事件回调与子会话（sessionId）路由。"""

    def __init__(self, ws_url: str, timeout: float = 15.0,
                 on_event: Optional[Callable] = None):
        # suppress_origin: 不带 Origin 头。否则接管"非本项目启动"的浏览器时，
        # 对方未开 --remote-allow-origins，会被 403 拒绝握手。
        self.ws = websocket.create_connection(
            ws_url, timeout=timeout, suppress_origin=True)
        self._id = 0
        self._send_lock = threading.Lock()
        self._cv = threading.Condition()
        self._pending: Dict[int, dict] = {}
        self.on_event = on_event
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        while not self._closed:
            try:
                raw = self.ws.recv()
            except Exception:
                break
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            mid = msg.get("id")
            if mid is not None:
                with self._cv:
                    self._pending[mid] = msg
                    self._cv.notify_all()
            elif self.on_event:
                try:
                    self.on_event(msg, self)
                except Exception:
                    pass
        self._closed = True

    def send(self, method: str, params: Optional[dict] = None,
             session_id: Optional[str] = None, timeout: float = 20.0):
        """发送命令并等待响应（必须等，否则命令可能被丢弃）。"""
        with self._cv:
            self._id += 1
            mid = self._id
        payload = {"id": mid, "method": method, "params": params or {}}
        if session_id:
            payload["sessionId"] = session_id
        try:
            with self._send_lock:
                self.ws.send(json.dumps(payload))
        except Exception:
            return None
        with self._cv:
            ok = self._cv.wait_for(lambda: mid in self._pending, timeout=timeout)
            return self._pending.pop(mid, None) if ok else None

    def send_nowait(self, method: str, params: Optional[dict] = None,
                    session_id: Optional[str] = None) -> None:
        """只发送不等响应。供事件回调（读线程）内部使用，避免自锁。"""
        with self._cv:
            self._id += 1
            mid = self._id
        payload = {"id": mid, "method": method, "params": params or {}}
        if session_id:
            payload["sessionId"] = session_id
        try:
            with self._send_lock:
                self.ws.send(json.dumps(payload))
        except Exception:
            pass

    def close(self) -> None:
        self._closed = True
        try:
            self.ws.close()
        except Exception:
            pass


def _worker_event_handler(p: "Profile", pre_js: str, page_js: str):
    """子 target 自动注入：
    - Worker / ServiceWorker：注入 Worker 前导码
    - 跨进程 iframe（OOPIF）：注入完整页面脚本 + 原生 Emulation 覆盖
    否则主框架已伪装、子框架还是真实值，检测站一眼看出矛盾。
    """
    def handler(msg: dict, sess: "CDPSession") -> None:
        if msg.get("method") != "Target.attachedToTarget":
            return
        params = msg.get("params") or {}
        info = params.get("targetInfo") or {}
        sid = params.get("sessionId")
        ttype = info.get("type")
        if not sid:
            return

        if ttype in WORKER_TYPES:
            # 读线程内只能"发而不等"，否则自锁（响应也要靠本线程读取）
            sess.send_nowait("Runtime.enable", {}, session_id=sid)
            sess.send_nowait("Runtime.evaluate", {"expression": pre_js}, session_id=sid)
            sess.send_nowait("Runtime.runIfWaitingForDebugger", {}, session_id=sid)
            return

        if ttype == "iframe":
            sess.send_nowait("Page.enable", {}, session_id=sid)
            sess.send_nowait("Runtime.enable", {}, session_id=sid)
            # 已加载的文档立即补打一次；后续文档靠 addScriptToEvaluateOnNewDocument
            sess.send_nowait("Runtime.evaluate", {"expression": page_js}, session_id=sid)
            sess.send_nowait("Page.addScriptToEvaluateOnNewDocument",
                             {"source": page_js}, session_id=sid)
            # 子框架同样走原生覆盖（子框架的真实 screen/UA 与主框架不一致也是破绽）
            for method, eparams in emulation_commands(p):
                sess.send_nowait(method, eparams, session_id=sid)
            sess.send_nowait("Target.setAutoAttach", {
                "autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True,
            }, session_id=sid)
    return handler


def _eval_js(sess: "CDPSession", expr: str, session_id: Optional[str] = None,
             timeout: float = 5.0):
    """在主世界求值并取回结果（by value）。失败返回 None。"""
    r = sess.send("Runtime.evaluate", {
        "expression": expr, "returnByValue": True, "awaitPromise": True,
    }, session_id=session_id, timeout=timeout)
    if not r:
        return None
    return (((r.get("result") or {}).get("result") or {}).get("value"))


def emulation_commands(p: "Profile", inner: Optional[dict] = None) -> list:
    """所有走 CDP 原生层的伪装项。

    这一层不产生任何 JS hook 痕迹 —— 数值由 Blink / 网络层直接给出，
    toString() 天然是 native，比注入稳得多。能用原生覆盖的一律不写 JS。

    inner: {"w": 视口宽, "h": 视口高}，用于原生覆盖 screen/DPR 时保持视口不变。
    """
    langs = [x.strip() for x in p.languages.split(",") if x.strip()]
    cmds = [
        ("Emulation.setTimezoneOverride", {"timezoneId": p.timezone}),
        ("Emulation.setLocaleOverride", {"locale": langs[0] if langs else "en-US"}),
        ("Emulation.setUserAgentOverride", {
            "userAgent": p.user_agent,
            "platform": p.platform,
            "acceptLanguage": p.languages,
            # Client Hints：不带这个，navigator.userAgentData 会暴露真实品牌/版本
            "userAgentMetadata": build_ua_metadata(p),
        }),
    ]

    if bool(getattr(p, "native_metrics", True)) and inner and inner.get("w"):
        w, h = int(inner["w"]), int(inner["h"])
        orient = ("landscapePrimary", 90) if w >= h else ("portraitPrimary", 0)
        cmds.append(("Emulation.setDeviceMetricsOverride", {
            "width": w, "height": h,
            "deviceScaleFactor": float(p.device_scale_factor),
            "mobile": False,
            "screenWidth": int(p.screen_width),
            "screenHeight": int(p.screen_height),
            "screenOrientation": {"type": orient[0], "angle": orient[1]},
            # 不改变真实窗口尺寸，只改页面"看到的"指标
            "dontSetVisibleSize": True,
        }))

    lat = float(getattr(p, "latitude", 0.0) or 0.0)
    lon = float(getattr(p, "longitude", 0.0) or 0.0)
    if lat or lon:
        cmds.append(("Emulation.setGeolocationOverride", {
            "latitude": lat, "longitude": lon,
            "accuracy": float(getattr(p, "geo_accuracy", 0.0) or 50.0) or 50.0,
        }))
        # 没有授权时 geolocation API 直接报 denied，反而与"定位可用"矛盾
        cmds.append(("Browser.grantPermissions", {
            "permissions": ["geolocation"],
        }))
    return cmds


def inject_target(ws_url: str, p: "Profile",
                  navigate_url: Optional[str] = None) -> CDPSession:
    """向 page target 注册指纹脚本 + 原生覆盖 + 子 target 自动附加，返回常驻会话。"""
    pre_js = _build_worker_pre(p)
    page_js = build_stealth_js(p)
    s = CDPSession(ws_url, on_event=_worker_event_handler(p, pre_js, page_js))
    s.send("Page.enable")
    s.send("Runtime.enable")
    # 1) 每个新文档注入指纹脚本（会话存活期间一直有效）
    s.send("Page.addScriptToEvaluateOnNewDocument", {"source": page_js})
    # 2) 原生层覆盖：先取当前视口尺寸，再按同一尺寸覆盖 screen/DPR，避免改变排版
    inner = _eval_js(s, "({w: innerWidth, h: innerHeight})") or {}
    for method, params in emulation_commands(p, inner if isinstance(inner, dict) else None):
        s.send(method, params)
    # 3) Worker / iframe 自动附加：一创建就注入（不暂停，避免卡死网站）
    s.send("Target.setAutoAttach", {
        "autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True,
    })
    time.sleep(0.06)
    if navigate_url:
        s.send("Page.navigate", {"url": navigate_url})
    return s


def injection_loop(p: "Profile", stop_event) -> None:
    """后台线程：为每个 page target 维持一条常驻注入会话。"""
    try:
        wait_cdp(p.port)
    except Exception:
        return
    sessions: Dict[str, CDPSession] = {}
    first_done = False
    while not stop_event.is_set():
        try:
            targets = _http_json(p.port, "/json/list")
        except Exception:
            time.sleep(1.0)
            continue

        alive = set()
        for t in targets:
            if t.get("type") != "page":
                continue
            tid = t.get("id")
            ws = t.get("webSocketDebuggerUrl")
            if not tid or not ws:
                continue
            alive.add(tid)
            if tid in sessions:
                continue
            try:
                nav = None
                if not first_done:
                    nav = p.home_url          # 首个标签页：注入后再导航到首页
                    first_done = True
                sessions[tid] = inject_target(ws, p, navigate_url=nav)
            except Exception:
                pass

        for tid in list(sessions.keys()):
            if tid not in alive:
                try:
                    sessions.pop(tid).close()
                except Exception:
                    pass
        time.sleep(1.0)

    for s in sessions.values():
        try:
            s.close()
        except Exception:
            pass
