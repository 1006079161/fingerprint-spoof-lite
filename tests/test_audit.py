# -*- coding: utf-8 -*-
"""体检逻辑单元测试：不连浏览器，直接喂采集值验证判定。

运行：
    python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.audit import verify  # noqa: E402
from core.models import Profile  # noqa: E402


def perfect_got(p: Profile) -> dict:
    """构造一份「完全正确」的采集结果。"""
    langs = [x.strip() for x in p.languages.split(",") if x.strip()]
    is_mac = "Mac" in p.platform
    return {
        "ua": p.user_agent,
        "platform": p.platform,
        "languages": langs,
        "tz": p.timezone,
        "hardwareConcurrency": int(p.hardware_concurrency),
        "deviceMemory": float(p.device_memory),
        "webdriver": "undefined",
        "screen": [int(p.screen_width), int(p.screen_height)],
        "colorDepth": 24,
        "dpr": float(p.device_scale_factor),
        "outer": [int(p.screen_width), int(p.screen_height)],
        "inner": [int(p.screen_width * 0.75), int(p.screen_height * 0.6)],
        "glVendor": p.webgl_vendor,
        "glRenderer": p.webgl_renderer,
        "uaCHPlatform": "macOS" if is_mac else "Windows",
        "canvasSame": True,
        "fontCheckMissing": False,
        "fontCheckHelvetica": is_mac,
        "fontCheckArial": not is_mac,
        "webgpu": True,
    }


class TestVerify(unittest.TestCase):
    def setUp(self):
        self.p = Profile(name="t", screen_width=1920, screen_height=1080,
                         hardware_concurrency=8, device_memory=8,
                         device_scale_factor=1.0)

    def test_all_pass(self):
        checks = verify(self.p, perfect_got(self.p))
        failed = [c for c in checks if not c["ok"]]
        self.assertEqual(failed, [], "不应有失败项: %s" % failed)

    def test_detects_cpu_mismatch(self):
        got = perfect_got(self.p)
        got["hardwareConcurrency"] = 16          # 真实机器值没被覆盖
        checks = {c["item"]: c for c in verify(self.p, got)}
        self.assertFalse(checks["CPU 核数"]["ok"])

    def test_detects_webdriver_leak(self):
        got = perfect_got(self.p)
        got["webdriver"] = "true"
        checks = {c["item"]: c for c in verify(self.p, got)}
        self.assertFalse(checks["webdriver"]["ok"])

    def test_detects_canvas_drift(self):
        got = perfect_got(self.p)
        got["canvasSame"] = False
        checks = {c["item"]: c for c in verify(self.p, got)}
        self.assertFalse(checks["Canvas 幂等"]["ok"])

    def test_detects_window_geometry_conflict(self):
        # 伪造 2560 屏幕，但视口只有 957 → 典型矛盾
        p = Profile(name="t", screen_width=2560, screen_height=1600,
                    device_scale_factor=2.0)
        got = perfect_got(p)
        got["inner"] = [957, 401]
        checks = {c["item"]: c for c in verify(p, got)}
        self.assertFalse(checks["视口/屏幕比例合理"]["ok"])

    def test_detects_font_leak(self):
        got = perfect_got(self.p)
        got["fontCheckMissing"] = True           # 没装的字体居然 check 通过
        checks = {c["item"]: c for c in verify(self.p, got)}
        self.assertFalse(checks["字体白名单生效"]["ok"])

    def test_detects_outer_exceeds_screen(self):
        got = perfect_got(self.p)
        got["outer"] = [3840, 2160]
        checks = {c["item"]: c for c in verify(self.p, got)}
        self.assertFalse(checks["outer 不超出 screen"]["ok"])


class TestProxyLanguageMap(unittest.TestCase):
    def test_known_countries(self):
        from core.proxycheck import LANG_BY_COUNTRY, _normalize
        self.assertEqual(LANG_BY_COUNTRY["US"], "en-US,en")
        self.assertEqual(LANG_BY_COUNTRY["JP"], "ja-JP,ja")

    def test_proxy_scheme_normalize(self):
        from core.proxycheck import _normalize
        self.assertEqual(_normalize("1.2.3.4:8080"), "http://1.2.3.4:8080")
        # socks5 必须升级成 socks5h，否则 DNS 在本地解析，等于泄漏
        self.assertEqual(_normalize("socks5://1.2.3.4:1080"),
                         "socks5h://1.2.3.4:1080")
        self.assertEqual(_normalize(""), "")


if __name__ == "__main__":
    unittest.main()
