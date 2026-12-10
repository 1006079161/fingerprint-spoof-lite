# -*- coding: utf-8 -*-
"""指纹引擎单元测试（不需要浏览器，纯函数级）。

运行：
    python -m unittest discover -s tests -v
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.fingerprint import (  # noqa: E402
    _stable_seed, build_chrome_args, build_font_list, build_stealth_js,
    build_ua_metadata, build_webgl_params, random_fingerprint,
)
from core.models import Profile  # noqa: E402


class TestSeed(unittest.TestCase):
    def test_deterministic(self):
        # 同一环境跨进程重启必须得到同一个种子，否则 Canvas 指纹会漂移
        self.assertEqual(_stable_seed("abc123"), _stable_seed("abc123"))

    def test_distinct(self):
        self.assertNotEqual(_stable_seed("abc123"), _stable_seed("abc124"))

    def test_range(self):
        for pid in ("", "0", "zzz", "f" * 32):
            v = _stable_seed(pid)
            self.assertGreater(v, 0)
            self.assertLess(v, 0x7FFFFFFF)


class TestRandomFingerprint(unittest.TestCase):
    def test_self_consistent(self):
        """随机出来的一整套必须内部自洽，不能出现 Mac UA + Windows 显卡。"""
        for _ in range(200):
            fp = random_fingerprint()
            ua, platform = fp["user_agent"], fp["platform"]
            renderer = fp["webgl_renderer"]
            if platform == "MacIntel":
                self.assertIn("Macintosh", ua)
                self.assertIn("Apple", renderer)
                self.assertEqual(fp["device_scale_factor"], 2.0)
            else:
                self.assertEqual(platform, "Win32")
                self.assertIn("Windows NT", ua)
                self.assertNotIn("Apple", renderer)

    def test_required_keys(self):
        fp = random_fingerprint()
        for k in ("user_agent", "platform", "languages", "timezone",
                  "screen_width", "screen_height", "hardware_concurrency",
                  "device_memory", "webgl_vendor", "webgl_renderer"):
            self.assertIn(k, fp)


class TestUaMetadata(unittest.TestCase):
    def test_major_version_tracks_ua(self):
        p = Profile(name="t", user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36"))
        meta = build_ua_metadata(p)
        brands = {b["brand"]: b["version"] for b in meta["brands"]}
        self.assertEqual(brands.get("Google Chrome"), "151")

    def test_platform_matches_navigator(self):
        self.assertEqual(build_ua_metadata(Profile(name="w"))["platform"], "Windows")
        mac = Profile(name="m", platform="MacIntel")
        self.assertEqual(build_ua_metadata(mac)["platform"], "macOS")


class TestWebglParams(unittest.TestCase):
    def _p(self, renderer):
        return Profile(name="t", webgl_renderer=renderer)

    def test_discrete_gpu_has_larger_texture_limit(self):
        nv = build_webgl_params(self._p(
            "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"))
        intel = build_webgl_params(self._p(
            "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"))
        self.assertGreater(nv["3379"], intel["3379"])

    def test_typed_array_markers(self):
        intel = build_webgl_params(self._p("ANGLE (Intel, Intel UHD Graphics 630)"))
        # 数组型必须带类型标记，注入侧才能还原成 Float32Array / Int32Array
        self.assertIn("f32", intel["33901"])
        self.assertIn("i32", intel["3386"])

    def test_apple_tier(self):
        apple = build_webgl_params(self._p("ANGLE (Apple, Apple M2, Metal)"))
        self.assertEqual(apple["33901"]["f32"], [1.0, 511.0])


class TestFonts(unittest.TestCase):
    def test_platform_default(self):
        win = build_font_list(Profile(name="w", platform="Win32"))
        mac = build_font_list(Profile(name="m", platform="MacIntel"))
        self.assertIn("Segoe UI", win)
        self.assertNotIn("Segoe UI", mac)
        self.assertIn("Helvetica", mac)

    def test_custom_override(self):
        p = Profile(name="t", fonts="Arial, Tahoma ,  ,Verdana")
        self.assertEqual(build_font_list(p), ["Arial", "Tahoma", "Verdana"])


class TestStealthJs(unittest.TestCase):
    def setUp(self):
        self.p = Profile(name="t", fonts="Arial", latitude=1.5, longitude=2.5)
        self.js = build_stealth_js(self.p)

    def test_placeholders_replaced(self):
        self.assertNotIn("__CFG__", self.js)
        self.assertNotIn("__WCFG__", self.js)

    def test_embeds_profile_values(self):
        self.assertIn("\"hc\": %d" % self.p.hardware_concurrency, self.js)
        self.assertIn(str(int(self.p.screen_width)), self.js)

    def test_contains_key_patches(self):
        for token in ("webdriver", "getParameter", "AudioBuffer",
                      "queryLocalFonts", "requestAdapter", "Worker"):
            self.assertIn(token, self.js)

    def test_cfg_is_valid_json(self):
        # CFG 必须是可解析的 JSON 字面量（防止手工拼接出错）
        start = self.js.index("var CFG = ")
        start = self.js.index("{", start)
        depth, end = 0, None
        for i in range(start, len(self.js)):
            if self.js[i] == "{":
                depth += 1
            elif self.js[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        json.loads(self.js[start:end])


class TestChromeArgs(unittest.TestCase):
    def test_no_force_device_scale(self):
        # 强制 scale 会把 CSS 视口压小，导致 inner/screen 比例矛盾
        args = build_chrome_args(Profile(name="t", device_scale_factor=2.0), "X")
        self.assertFalse(any(a.startswith("--force-device-scale-factor") for a in args))

    def test_privacy_flags(self):
        args = build_chrome_args(Profile(name="t", webrtc_disabled=True), "X")
        self.assertIn("--force-webrtc-ip-handling-policy=disable_non_proxied_udp", args)
        self.assertIn("--disable-blink-features=AutomationControlled", args)

    def test_proxy_passed(self):
        args = build_chrome_args(Profile(name="t", proxy="socks5://1.2.3.4:1080"), "X")
        self.assertIn("--proxy-server=socks5://1.2.3.4:1080", args)


if __name__ == "__main__":
    unittest.main()
