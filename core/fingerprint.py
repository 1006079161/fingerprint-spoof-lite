# -*- coding: utf-8 -*-
"""指纹引擎：参数生成、Chrome 启动参数、stealth 注入脚本。"""
import json
import random
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import Profile

# 本地浏览器路径（可改）
CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def find_browser() -> str:
    import os
    for p in CHROME_PATHS:
        if os.path.exists(p):
            return p
    raise FileNotFoundError("未找到 Chrome/Edge，请在 fingerprint.py 里配置 CHROME_PATHS")


# ---- 指纹随机生成：按「设备基线」成套生成，保证自洽 ----
_DEVICES = [
    # (platform, ua_platform, screen, dpr, cores, mem, vendor, renderer)
    ("Win32", "Windows NT 10.0; Win64; x64", (1920, 1080), 1.0, 8, 8,
     "Google Inc. (Intel)",
     "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Win32", "Windows NT 10.0; Win64; x64", (2560, 1440), 1.0, 12, 16,
     "Google Inc. (NVIDIA)",
     "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Win32", "Windows NT 10.0; Win64; x64", (1366, 768), 1.0, 4, 8,
     "Google Inc. (Intel)",
     "ANGLE (Intel, Intel(R) HD Graphics 620 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("MacIntel", "Macintosh; Intel Mac OS X 10_15_7", (1680, 1050), 2.0, 8, 8,
     "Google Inc. (Apple)",
     "ANGLE (Apple, Apple M1, OpenGL 4.1)"),
    ("MacIntel", "Macintosh; Intel Mac OS X 10_15_7", (2560, 1600), 2.0, 10, 16,
     "Google Inc. (Apple)",
     "ANGLE (Apple, Apple M2, Metal)"),
]

_UAS = {
    "Win32": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36",
    "MacIntel": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36",
}

_LOCALES = [
    ("zh-CN,zh", "Asia/Shanghai"),
    ("en-US,en", "America/New_York"),
    ("en-US,en", "America/Los_Angeles"),
    ("en-GB,en", "Europe/London"),
    ("ja-JP,ja", "Asia/Tokyo"),
]


def random_fingerprint() -> dict:
    """生成一套内部自洽的指纹参数。"""
    platform, _ua_plat, screen, dpr, cores, mem, vendor, renderer = random.choice(_DEVICES)
    langs, tz = random.choice(_LOCALES)
    return {
        "user_agent": _UAS[platform],
        "platform": platform,
        "languages": langs,
        "timezone": tz,
        "screen_width": screen[0],
        "screen_height": screen[1],
        "device_scale_factor": dpr,
        "hardware_concurrency": cores,
        "device_memory": float(mem),
        "webgl_vendor": vendor,
        "webgl_renderer": renderer,
    }


def build_ua_metadata(p: "Profile") -> dict:
    """构造 Client Hints 元数据，保证 navigator.userAgentData 与 UA 字符串自洽。"""
    major = "158"
    try:
        import re as _re
        m = _re.search(r"Chrome/(\d+)", p.user_agent)
        if m:
            major = m.group(1)
    except Exception:
        pass
    is_mac = "Mac" in p.platform
    return {
        "brands": [
            {"brand": "Not:A-Brand", "version": "24"},
            {"brand": "Chromium", "version": major},
            {"brand": "Google Chrome", "version": major},
        ],
        "fullVersionList": [
            {"brand": "Not:A-Brand", "version": "24.0.0.0"},
            {"brand": "Chromium", "version": "%s.0.0.0" % major},
            {"brand": "Google Chrome", "version": "%s.0.0.0" % major},
        ],
        "fullVersion": "%s.0.0.0" % major,
        "platform": "macOS" if is_mac else "Windows",
        "platformVersion": "14.5.0" if is_mac else "10.0.0",
        "architecture": "arm" if is_mac else "x86",
        "model": "",
        "mobile": False,
        "bitness": "64",
        "wow64": False,
    }


def build_stealth_js(p: "Profile") -> str:
    """生成注入到每个文档的 stealth 脚本（参数由 profile 决定）。"""
    cfg = {
        "platform": p.platform,
        "languages": [x.strip() for x in p.languages.split(",") if x.strip()],
        "hc": int(p.hardware_concurrency),
        "dm": float(p.device_memory),
        "vendor": p.webgl_vendor,
        "renderer": p.webgl_renderer,
        "canvasNoise": bool(p.canvas_noise),
        "audioNoise": bool(p.audio_noise),
        "screenW": int(p.screen_width),
        "screenH": int(p.screen_height),
        "availGap": 40,
        "dpr": float(p.device_scale_factor),
        "seed": _stable_seed(p.id),
        "workerPatch": True,
        "workerPre": _build_worker_pre(p),
        "gpuInfo": _build_gpu_info(p),
        "glParams": build_webgl_params(p),
        "fonts": build_font_list(p),
        "conn": {
            "effectiveType": getattr(p, "connection_type", "wifi") or "wifi",
            "rtt": 50,
            "downlink": 10,
            "saveData": False,
        },
    }
    return r"""
(function () {
  'use strict';
  var CFG = __CFG__;

  // ===== 0) 反检测地基：被改写的函数/访问器必须仍"看起来是原生" =====
  // 否则检测站一句 fn.toString() 就能看到 function () { return val; }，直接判定被 hook。
  var NATIVE_MAP = new WeakMap();
  var origToString = Function.prototype.toString;
  var fakeNative = function (fn, sig) {
    try { NATIVE_MAP.set(fn, sig); } catch (e) {}
    return fn;
  };
  try {
    var patchedToString = fakeNative(function () {
      try {
        if (NATIVE_MAP.has(this)) { return NATIVE_MAP.get(this); }
      } catch (e) {}
      return origToString.apply(this, arguments);
    }, 'function toString() { [native code] }');
    Object.defineProperty(Function.prototype, 'toString', {
      value: patchedToString, writable: true, enumerable: false, configurable: true
    });
  } catch (e) {}

  var defineGetter = function (proto, prop, val) {
    try {
      var get = fakeNative(function () { return val; },
                           'function get ' + prop + '() { [native code] }');
      // 原生 accessor 的 name 是 "get prop"，缺了就是明显破绽
      try { Object.defineProperty(get, 'name', { value: 'get ' + prop, configurable: true }); } catch (e) {}
      var d = Object.getOwnPropertyDescriptor(proto, prop);
      Object.defineProperty(proto, prop, {
        get: get,
        set: d && d.set ? d.set : undefined,
        enumerable: true,
        configurable: true
      });
    } catch (e) {}
  };

  var wrapMethod = function (proto, name, wrapper, sig) {
    try {
      var orig = proto[name];
      if (!orig) { return; }
      proto[name] = fakeNative(function () { return wrapper.apply(this, arguments); },
                               sig || ('function ' + name + '() { [native code] }'));
      proto[name].toString = fakeNative(function () { return NATIVE_MAP.get(proto[name]); },
                                        'function toString() { [native code] }');
      Object.defineProperty(proto[name], 'name', { value: name, configurable: true });
    } catch (e) {}
  };

  // ===== 1) webdriver / navigator 基础项 =====
  try {
    var wdGet = fakeNative(function () { return undefined; },
                           'function get webdriver() { [native code] }');
    Object.defineProperty(Navigator.prototype, 'webdriver', {
      get: wdGet, enumerable: true, configurable: true
    });
  } catch (e) {}

  defineGetter(Navigator.prototype, 'platform', CFG.platform);
  defineGetter(Navigator.prototype, 'hardwareConcurrency', CFG.hc);
  defineGetter(Navigator.prototype, 'deviceMemory', CFG.dm);
  defineGetter(Navigator.prototype, 'vendor', 'Google Inc.');
  defineGetter(Navigator.prototype, 'maxTouchPoints', 0);

  // languages 用 getter 返回冻结数组（与原生一致：返回同一份只读快照）
  try {
    var langs = Object.freeze(CFG.languages.slice());
    var lgGet = fakeNative(function () { return langs; },
                           'function get languages() { [native code] }');
    Object.defineProperty(Navigator.prototype, 'languages', {
      get: lgGet, enumerable: true, configurable: true
    });
    var langGet = fakeNative(function () { return langs[0]; },
                             'function get language() { [native code] }');
    Object.defineProperty(Navigator.prototype, 'language', {
      get: langGet, enumerable: true, configurable: true
    });
  } catch (e) {}

  // ===== 2) screen / devicePixelRatio =====
  try {
    var sp = { width: CFG.screenW, height: CFG.screenH,
               availWidth: CFG.screenW, availHeight: CFG.screenH - CFG.availGap,
               colorDepth: 24, pixelDepth: 24 };
    Object.keys(sp).forEach(function (k) { defineGetter(Screen.prototype, k, sp[k]); });
  } catch (e) {}
  try {
    var dprGet = fakeNative(function () { return CFG.dpr; },
                            'function get devicePixelRatio() { [native code] }');
    Object.defineProperty(window, 'devicePixelRatio', {
      get: dprGet, enumerable: true, configurable: true
    });
  } catch (e) {}

  // ===== 3) WebGL 参数族：不只 vendor/renderer，限制值也必须匹配这块显卡 =====
  // 检测站会交叉比对 MAX_TEXTURE_SIZE / 精度格式 / 支持扩展：若 renderer 说是入门核显，
  // 但 MAX_TEXTURE_SIZE 报 32768（真实独显），一样是矛盾。
  var patchGL = function (proto) {
    try {
      var orig = proto.getParameter;
      var gp = CFG.glParams || {};
      var wrap = fakeNative(function (q) {
        if (q === 37445) { return CFG.vendor; }
        if (q === 37446) { return CFG.renderer; }
        var k = String(q);
        if (Object.prototype.hasOwnProperty.call(gp, k)) {
          var v = gp[k];
          if (v && typeof v === 'object') {
            return v.f32 ? new Float32Array(v.f32) : new Int32Array(v.i32);
          }
          return v;
        }
        return orig.call(this, q);
      }, 'function getParameter() { [native code] }');
      Object.defineProperty(wrap, 'name', { value: 'getParameter', configurable: true });
      proto.getParameter = wrap;
      if (gp.vertexUniform && proto.getShaderPrecisionFormat) {
        var origSpf = proto.getShaderPrecisionFormat;
        wrapMethod(proto, 'getShaderPrecisionFormat', function (a, b) {
          var r = origSpf.call(this, a, b);
          try {
            Object.defineProperty(r, 'precision', { get: fakeNative(function () {
              return gp.precision;
            }, 'function get precision() { [native code] }'), configurable: true });
          } catch (e) {}
          return r;
        }, 'function getShaderPrecisionFormat() { [native code] }');
      }
    } catch (e) {}
  };
  if (window.WebGLRenderingContext) { patchGL(WebGLRenderingContext.prototype); }
  if (window.WebGL2RenderingContext) { patchGL(WebGL2RenderingContext.prototype); }

  // ===== 4) Canvas 噪声（幂等：同一画布内容永远得到同一结果）=====
  if (CFG.canvasNoise) {
    try {
      var CANVAS_BASE = new WeakMap();
      var nz = function (a, b, c, d) {
        var h = (CFG.seed ^ (a * 374761393) ^ (b * 668265263) ^
                 (c * 1442695040) ^ (d * 2246822519)) >>> 0;
        h = (h ^ (h >>> 13)) >>> 0;
        h = (h * 1274126177) >>> 0;
        return h;
      };
      var dirty = function (canvas) {
        try {
          var ctx = canvas.getContext('2d');
          if (!ctx || !canvas.width || !canvas.height) { return; }
          var w = Math.min(canvas.width, 64), h = Math.min(canvas.height, 64);
          var cur = ctx.getImageData(0, 0, w, h);
          var rec = CANVAS_BASE.get(canvas);
          // 首次读取时快照原始像素；之后永远基于快照计算，避免噪声累积漂移
          if (!rec || rec.w !== w || rec.h !== h || rec.len !== cur.data.length) {
            rec = { w: w, h: h, len: cur.data.length, data: new Uint8ClampedArray(cur.data) };
            CANVAS_BASE.set(canvas, rec);
          }
          var out = ctx.createImageData(w, h);
          out.data.set(rec.data);
          for (var y = 0; y < h; y++) {
            for (var x = 0; x < w; x++) {
              var i = (y * w + x) * 4;
              var v = nz(x, y, rec.data[i] | (rec.data[i + 1] << 8) | (rec.data[i + 2] << 16),
                         rec.data[i + 3]);
              out.data[i] = (rec.data[i] + (v & 1)) & 0xff;
            }
          }
          ctx.putImageData(out, 0, 0);
        } catch (e) {}
      };
      var origToDataURL = HTMLCanvasElement.prototype.toDataURL;
      var origToBlob = HTMLCanvasElement.prototype.toBlob;
      wrapMethod(HTMLCanvasElement.prototype, 'toDataURL', function () {
        dirty(this);
        return origToDataURL.apply(this, arguments);
      });
      if (origToBlob) {
        wrapMethod(HTMLCanvasElement.prototype, 'toBlob', function () {
          dirty(this);
          return origToBlob.apply(this, arguments);
        });
      }
    } catch (e) {}
  }

  // ===== 5) Audio 指纹噪声 =====
  // 主流检测走 OfflineAudioContext.startRendering + AudioBuffer.getChannelData，
  // 只补 AnalyserNode 完全无效，必须从 AudioBuffer 出口加噪声。
  if (CFG.audioNoise) {
    try {
      var origGetChannel = AudioBuffer.prototype.getChannelData;
      var AB_BASE = new WeakMap();
      wrapMethod(AudioBuffer.prototype, 'getChannelData', function (ch) {
        var arr = origGetChannel.call(this, ch);
        try {
          var rec = AB_BASE.get(this);
          if (!rec) { rec = { copy: new Float32Array(arr) }; AB_BASE.set(this, rec); }
          var s = (CFG.seed ^ 0x9e3779b9) | 0;
          for (var i = 0; i < arr.length; i++) {
            s = (s * 1103515245 + 12345) & 0x7fffffff;
            arr[i] = rec.copy[i] + ((((s >> 16) & 0xff) / 255) - 0.5) * 1e-7;
          }
        } catch (e) {}
        return arr;
      });
    } catch (e) {}
    try {
      var origGetFloat = AnalyserNode.prototype.getFloatFrequencyData;
      wrapMethod(AnalyserNode.prototype, 'getFloatFrequencyData', function (arr) {
        origGetFloat.call(this, arr);
        var s = CFG.seed | 0;
        for (var i = 0; i < arr.length; i++) {
          s = (s * 1103515245 + 12345) & 0x7fffffff;
          arr[i] += (((s >> 16) & 0xff) / 255 - 0.5) * 0.02;
        }
        return arr;
      });
    } catch (e) {}
  }

  // ===== 5.05) WebGPU 适配器信息（不伪装就等于直接报真实显卡）=====
  if (CFG.gpuInfo && navigator.gpu && navigator.gpu.requestAdapter) {
    try {
      var origRA = navigator.gpu.requestAdapter;
      var spoofAdapter = function (adapter) {
        try {
          var inf = adapter && adapter.info;
          if (!inf) { return adapter; }
          var keys = ['vendor', 'architecture', 'device', 'description'];
          keys.forEach(function (k) {
            if (CFG.gpuInfo[k] === undefined) { return; }
            try {
              var d = Object.getOwnPropertyDescriptor(inf, k);
              var get = fakeNative(function () { return CFG.gpuInfo[k]; },
                                   'function get ' + k + '() { [native code] }');
              try { Object.defineProperty(get, 'name', { value: 'get ' + k, configurable: true }); } catch (e) {}
              Object.defineProperty(inf, k, {
                get: get, set: d && d.set ? d.set : undefined,
                enumerable: true, configurable: true
              });
            } catch (e) {}
          });
        } catch (e) {}
        return adapter;
      };
      navigator.gpu.requestAdapter = fakeNative(function () {
        var p = origRA.apply(this, arguments);
        if (p && p.then) { return p.then(spoofAdapter); }
        return spoofAdapter(p);
      }, 'function requestAdapter() { [native code] }');
    } catch (e) {}
  }

  // ===== 5.1) Worker 内同样伪装 =====
  // 主线程伪造了 GPU/CPU，但 Worker 是独立 JS 全局，拿不到主线程补丁。
  // creepjs 正是在 Worker 里读 GPU，会读到真实显卡 → 主线程与 Worker 自相矛盾。
  // 做法：劫持 Worker 构造器，把脚本源码前面拼上伪装前导码再以 blob 方式启动。
  if (CFG.workerPatch && window.Worker) {
    try {
      var WorkerOrig = window.Worker;
      var WORKER_PRE = CFG.workerPre;
      var PatchedWorker = function (scriptURL, options) {
        try {
          var opts = options || {};
          var isModule = opts.type === 'module';
          var xhr = new XMLHttpRequest();
          xhr.open('GET', String(scriptURL), false);   // 同步读取，保证构造器同步返回
          xhr.send(null);
          var src = xhr.responseText;
          if (!src) { return new WorkerOrig(scriptURL, options); }
          // 模块脚本里若有 import/export，改写会破坏相对路径解析，保守放行
          if (isModule && /\b(import|export)\b/.test(src)) {
            return new WorkerOrig(scriptURL, options);
          }
          var blob = new Blob([WORKER_PRE + '\n' + src], { type: 'text/javascript' });
          var burl = URL.createObjectURL(blob);
          var w = new WorkerOrig(burl, isModule ? { type: 'module' } : options);
          setTimeout(function () { URL.revokeObjectURL(burl); }, 10000);
          return w;
        } catch (e) {
          return new WorkerOrig(scriptURL, options);
        }
      };
      PatchedWorker.prototype = WorkerOrig.prototype;
      Object.defineProperty(PatchedWorker, 'name', { value: 'Worker', configurable: true });
      window.Worker = fakeNative(PatchedWorker,
                                 'function Worker() { [native code] }');
    } catch (e) {}
  }

  // ===== 5.2) 字体枚举：FontFaceSet / Local Font Access 只暴露本机应有的字体 =====
  // 字体是极强的平台指纹（不同系统装的字不一样）。真实机器上枚举不到"没装的字体"，
  // 若我们伪造了 macOS 却报出 Segoe UI，等于自曝。这里按白名单回答。
  if (CFG.fonts && CFG.fonts.length) {
    try {
      var FONT_SET = Object.create(null);
      CFG.fonts.forEach(function (f) { FONT_SET[String(f).toLowerCase()] = true; });
      var hasFont = function (spec) {
        var m = /^\s*(?:\d+(?:\.\d+)?(?:px|pt|em|rem|%)?\s+)?(?:[\w-]+\s+)*?['"]?([^'"]+?)['"]?\s*$/.exec(String(spec) || '');
        var fam = (m && m[1] ? m[1] : String(spec || '')).trim().toLowerCase();
        return !!FONT_SET[fam];
      };
      if (window.FontFaceSet && FontFaceSet.prototype.check) {
        wrapMethod(FontFaceSet.prototype, 'check', function (font, text) {
          try { if (!hasFont(font)) { return false; } } catch (e) {}
          return true;
        }, 'function check() { [native code] }');
      }
      // Chrome 的 Local Font Access API（部分检测站用它一次性拉全部字体）
      if (navigator.queryLocalFonts) {
        var origQLF = navigator.queryLocalFonts;
        Object.defineProperty(navigator, 'queryLocalFonts', {
          value: fakeNative(function () {
            return Promise.resolve(CFG.fonts.map(function (f) {
              return { family: f, fullName: f, postscriptName: f.replace(/\s+/g, ''),
                       style: 'Regular', weight: '400' };
            }));
          }, 'function queryLocalFonts() { [native code] }'),
          writable: true, enumerable: true, configurable: true
        });
        void origQLF;
      }
    } catch (e) {}
  }

  // ===== 5.3) NetworkInformation：与"真实宽带用户"一致，别留空对象 =====
  try {
    if (CFG.conn) {
      var connProto = window.NetworkInformation && NetworkInformation.prototype;
      if (connProto) {
        ['effectiveType', 'rtt', 'downlink', 'saveData'].forEach(function (k) {
          if (CFG.conn[k] !== undefined) { defineGetter(connProto, k, CFG.conn[k]); }
        });
      }
    }
  } catch (e) {}

  // ===== 5.4) 窗口尺寸：outer 不能大于伪造的 screen，否则一眼矛盾 =====
  try {
    var owGet = fakeNative(function () { return CFG.screenW; },
                           'function get outerWidth() { [native code] }');
    var ohGet = fakeNative(function () { return CFG.screenH; },
                           'function get outerHeight() { [native code] }');
    Object.defineProperty(window, 'outerWidth', { get: owGet, enumerable: true, configurable: true });
    Object.defineProperty(window, 'outerHeight', { get: ohGet, enumerable: true, configurable: true });
    Object.defineProperty(window, 'screenLeft', { get: fakeNative(function () { return 0; },
      'function get screenLeft() { [native code] }'), enumerable: true, configurable: true });
    Object.defineProperty(window, 'screenX', { get: fakeNative(function () { return 0; },
      'function get screenX() { [native code] }'), enumerable: true, configurable: true });
    Object.defineProperty(window, 'screenTop', { get: fakeNative(function () { return 0; },
      'function get screenTop() { [native code] }'), enumerable: true, configurable: true });
    Object.defineProperty(window, 'screenY', { get: fakeNative(function () { return 0; },
      'function get screenY() { [native code] }'), enumerable: true, configurable: true });
  } catch (e) {}

  // ===== 6) permissions 一致性 =====
  try {
    var np = window.navigator.permissions;
    var origQuery = np.query;
    np.query = fakeNative(function (params) {
      if (params && params.name === 'notifications') {
        return Promise.resolve({ state: Notification.permission, onchange: null });
      }
      return origQuery.apply(this, arguments);
    }, 'function query() { [native code] }');
  } catch (e) {}

  // ===== 7) chrome 对象（headful 本来就有，缺失时补齐）=====
  if (!window.chrome) { window.chrome = {}; }
  if (!window.chrome.runtime) { window.chrome.runtime = {}; }
})();
""".replace("__CFG__", json.dumps(cfg, ensure_ascii=False))


def build_chrome_args(p: "Profile", profile_dir: str) -> list:
    """构造 Chrome 启动参数。"""
    try:
        browser = find_browser()
    except FileNotFoundError:
        # 找不到时交给系统 PATH，错误留到启动阶段暴露（便于单测/CI 跑纯逻辑）
        browser = "chrome"
    args = [
        browser,
        f"--user-data-dir={profile_dir}",
        f"--remote-debugging-port={p.port}",
        "--remote-debugging-address=127.0.0.1",
        "--remote-allow-origins=*",
        f"--window-size={p.screen_width},{p.screen_height}",
        f"--lang={p.languages.split(',')[0]}",
        f"--user-agent={p.user_agent}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-blink-features=AutomationControlled",
        "--disable-features=Translate,BackForwardCache",
        "--disable-popup-blocking",
        "--disable-background-networking",
        "--disable-sync",
        "--password-store=basic",
        "--use-mock-keychain",
    ]
    if p.proxy:
        args.append(f"--proxy-server={p.proxy}")
    # 注意：不要用 --force-device-scale-factor 来伪造 DPR。
    # 在 1080p 主机上强制 scale=2 会把 CSS 视口压到 ~957x401，
    # 而 screen 伪造成 2560x1600，inner/screen 比例立刻自相矛盾。
    # DPR 由 CDP Emulation.setDeviceMetricsOverride 以「视口尺寸不变」的方式覆盖。
    args.append("--window-position=0,0")
    if p.webrtc_disabled:
        # 限制 WebRTC 只走代理，防止真实 IP 泄漏
        args.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
    # 初始空白页：注入指纹脚本后再导航到首页，确保首页也生效
    args.append("about:blank")
    return args


def _stable_seed(profile_id: str) -> int:
    """确定性种子：同一环境无论重启多少次，Canvas/Audio 噪声都一致。"""
    import hashlib
    h = hashlib.md5(("fp:" + str(profile_id)).encode("utf-8")).hexdigest()
    return int(h[:8], 16) % 0x7ffffffe + 1


def _build_worker_pre(p: "Profile") -> str:
    """Worker 全局作用域的指纹伪装前导码（Worker 拿不到主线程补丁）。"""
    ua = p.user_agent
    cfg = {
        "platform": p.platform,
        "hc": int(p.hardware_concurrency),
        "dm": float(p.device_memory),
        "ua": ua,
        "appVersion": ua.replace("Mozilla/", "", 1),
        "language": (p.languages.split(",")[0] or "en-US").strip(),
        "languages": [x.strip() for x in p.languages.split(",") if x.strip()],
        "vendor": p.webgl_vendor,
        "renderer": p.webgl_renderer,
        "glParams": build_webgl_params(p),
    }
    return r"""
(function(){
  var C = __WCFG__;
  var NP = null;
  try { NP = Object.getPrototypeOf(self.navigator); } catch (e) {}
  var NM = new WeakMap(), ots = Function.prototype.toString;
  var fn = function (f, s) { try { NM.set(f, s); } catch (e) {} return f; };
  try {
    Object.defineProperty(Function.prototype, 'toString', {
      value: fn(function () {
        try { if (NM.has(this)) { return NM.get(this); } } catch (e) {}
        return ots.apply(this, arguments);
      }, 'function toString() { [native code] }'),
      writable: true, enumerable: false, configurable: true
    });
  } catch (e) {}
  var dg = function (proto, prop, val) {
    try {
      var d = Object.getOwnPropertyDescriptor(proto, prop);
      Object.defineProperty(proto, prop, {
        get: fn(function () { return val; },
                'function get ' + prop + '() { [native code] }'),
        set: d && d.set ? d.set : undefined,
        enumerable: true, configurable: true
      });
    } catch (e) {}
  };
  if (NP) {
    dg(NP, 'platform', C.platform);
    dg(NP, 'hardwareConcurrency', C.hc);
    dg(NP, 'deviceMemory', C.dm);
    dg(NP, 'userAgent', C.ua);
    dg(NP, 'appVersion', C.appVersion);
    dg(NP, 'vendor', 'Google Inc.');
    dg(NP, 'language', C.language);
    dg(NP, 'languages', Object.freeze(C.languages.slice()));
    dg(NP, 'maxTouchPoints', 0);
  }
  var pgl = function (proto) {
    try {
      var o = proto.getParameter;
      var gp = C.glParams || {};
      var w = fn(function (q) {
        if (q === 37445) { return C.vendor; }
        if (q === 37446) { return C.renderer; }
        var k = String(q);
        if (Object.prototype.hasOwnProperty.call(gp, k)) {
          var v = gp[k];
          if (v && typeof v === 'object') {
            return v.f32 ? new Float32Array(v.f32) : new Int32Array(v.i32);
          }
          return v;
        }
        return o.call(this, q);
      }, 'function getParameter() { [native code] }');
      Object.defineProperty(w, 'name', { value: 'getParameter', configurable: true });
      proto.getParameter = w;
    } catch (e) {}
  };
  try { if (self.WebGLRenderingContext) { pgl(self.WebGLRenderingContext.prototype); } } catch (e) {}
  try { if (self.WebGL2RenderingContext) { pgl(self.WebGL2RenderingContext.prototype); } } catch (e) {}
})();
""".replace("__WCFG__", json.dumps(cfg, ensure_ascii=False)).strip()


def _build_gpu_info(p: "Profile") -> dict:
    """WebGPU adapter.info 的伪造值，必须与 WebGL renderer 指向同一块显卡。"""
    r = (p.webgl_renderer or "").lower()
    if "nvidia" in r:
        return {"vendor": "nvidia", "architecture": "ampere",
                "device": "", "description": "NVIDIA GeForce"}
    if "apple" in r or "m1" in r or "m2" in r:
        return {"vendor": "apple", "architecture": "apple-m1",
                "device": "", "description": "Apple GPU"}
    if "amd" in r or "radeon" in r:
        return {"vendor": "amd", "architecture": "rdna-2",
                "device": "", "description": "AMD GPU"}
    return {"vendor": "intel", "architecture": "gen-12lp",
            "device": "", "description": "Intel GPU"}


# ---------------------------------------------------------------------------
# WebGL 能力参数：按显卡档次给一套自洽的取值
# 只改 vendor/renderer 不改限制值，会出现「入门核显却有 32768 纹理上限」的矛盾。
# ---------------------------------------------------------------------------
_GPU_TIERS = {
    "nvidia-discrete": {
        "tex": 32768, "viewport": 32768, "point": [1.0, 2048.0],
        "vertexUniform": 4096, "fragmentUniform": 4096,
    },
    "amd-discrete": {
        "tex": 16384, "viewport": 16384, "point": [1.0, 2048.0],
        "vertexUniform": 4095, "fragmentUniform": 4095,
    },
    "intel-integrated": {
        "tex": 16384, "viewport": 16384, "point": [1.0, 1024.0],
        "vertexUniform": 4096, "fragmentUniform": 4096,
    },
    "apple-silicon": {
        "tex": 16384, "viewport": 16384, "point": [1.0, 511.0],
        "vertexUniform": 4096, "fragmentUniform": 1024,
    },
}


def _gpu_tier(p: "Profile") -> str:
    r = (p.webgl_renderer or "").lower()
    if "apple" in r or "m1" in r or "m2" in r or "metal" in r:
        return "apple-silicon"
    if "nvidia" in r or "geforce" in r or "rtx" in r or "gtx" in r:
        return "nvidia-discrete"
    if "amd" in r or "radeon" in r:
        return "amd-discrete"
    return "intel-integrated"


def build_webgl_params(p: "Profile") -> dict:
    """生成 WebGL getParameter 的覆盖表（键为 WebGL 枚举值，字符串化）。

    数组型参数用 {"f32": [...]} / {"i32": [...]} 标记，注入侧会还原成对应 TypedArray，
    否则检测代码里 `x instanceof Float32Array` 会直接暴露。
    """
    t = _GPU_TIERS[_gpu_tier(p)]
    tex, vp = t["tex"], t["viewport"]
    return {
        "3379": tex,                                   # MAX_TEXTURE_SIZE
        "34024": tex,                                  # MAX_RENDERBUFFER_SIZE
        "3378": tex,                                   # MAX_CUBE_MAP_TEXTURE_SIZE
        "3386": {"i32": [vp, vp]},                     # MAX_VIEWPORT_DIMS
        "34921": 32,                                   # MAX_COMBINED_TEXTURE_IMAGE_UNITS
        "34930": 16,                                   # MAX_TEXTURE_IMAGE_UNITS
        "35660": 16,                                   # MAX_VERTEX_ATTRIBS
        "35661": t["vertexUniform"],                   # MAX_VERTEX_UNIFORM_VECTORS
        "36349": t["fragmentUniform"],                 # MAX_FRAGMENT_UNIFORM_VECTORS
        "36347": 1024,                                 # MAX_VERTEX_TEXTURE_IMAGE_UNITS
        "33901": {"f32": t["point"]},                  # ALIASED_POINT_SIZE_RANGE
        "33902": {"f32": [1.0, 1.0]},                  # ALIASED_LINE_WIDTH_RANGE
        "vertexUniform": t["vertexUniform"],
        "precision": 23,
    }


# ---------------------------------------------------------------------------
# 字体清单：按平台给一份"这台机器真的有"的字体表
# ---------------------------------------------------------------------------
_FONTS_WIN = [
    "Arial", "Arial Black", "Calibri", "Cambria", "Cambria Math", "Candara",
    "Comic Sans MS", "Consolas", "Constantia", "Corbel", "Courier New",
    "Ebrima", "Franklin Gothic Medium", "Gabriola", "Gadugi", "Georgia",
    "Impact", "Lucida Console", "Lucida Sans Unicode", "Malgun Gothic",
    "Microsoft JhengHei", "Microsoft YaHei", "MingLiU-ExtB", "MS Gothic",
    "NSimSun", "Palatino Linotype", "Segoe Print", "Segoe Script", "Segoe UI",
    "SimSun", "Sylfaen", "Tahoma", "Times New Roman", "Trebuchet MS",
    "Verdana", "Webdings", "Wingdings",
]

_FONTS_MAC = [
    "American Typewriter", "Andale Mono", "Apple Chancery", "Arial",
    "Arial Black", "Avenir", "Avenir Next", "Baskerville", "Big Caslon",
    "Brush Script MT", "Chalkboard", "Cochin", "Comic Sans MS", "Copperplate",
    "Courier New", "Didot", "Futura", "Geneva", "Georgia", "Gill Sans",
    "Helvetica", "Helvetica Neue", "Herculanum", "Hoefler Text", "Impact",
    "Lucida Grande", "Marker Felt", "Menlo", "Monaco", "Optima", "Palatino",
    "Papyrus", "Skia", "Tahoma", "Times New Roman", "Trebuchet MS", "Verdana",
]


def build_font_list(p: "Profile") -> list:
    """字体白名单：优先用 profile 自定义，否则按平台给默认表。"""
    raw = getattr(p, "fonts", "") or ""
    if raw.strip():
        items = [x.strip() for x in raw.split(",") if x.strip()]
        if items:
            return items
    return list(_FONTS_MAC) if "Mac" in (p.platform or "") else list(_FONTS_WIN)
