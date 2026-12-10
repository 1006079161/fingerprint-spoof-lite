# -*- coding: utf-8 -*-
"""Profile 数据模型与持久化。"""
import json
import os
import time
import uuid
from dataclasses import dataclass, asdict, field
from typing import List, Optional

# shell/ 目录
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(APP_DIR, "data")
PROFILES_DIR = os.path.join(DATA_DIR, "profiles")
PROFILES_FILE = os.path.join(DATA_DIR, "profiles.json")

os.makedirs(PROFILES_DIR, exist_ok=True)


@dataclass
class Profile:
    name: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    # 网络
    port: int = 9222                      # Chrome 远程调试端口
    proxy: str = ""                       # 例: http://127.0.0.1:8080 或 socks5://ip:port

    # 指纹（默认值为一套自洽的 Windows 桌面配置）
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
    )
    platform: str = "Win32"
    languages: str = "zh-CN,zh"
    timezone: str = "Asia/Shanghai"
    screen_width: int = 1920
    screen_height: int = 1080
    device_scale_factor: float = 1.0
    hardware_concurrency: int = 8
    device_memory: float = 8
    webgl_vendor: str = "Google Inc. (Intel)"
    webgl_renderer: str = (
        "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"
    )
    canvas_noise: bool = True
    audio_noise: bool = True
    webrtc_disabled: bool = True
    # 字体白名单（逗号分隔，留空则按 platform 自动给一套）
    fonts: str = ""
    # 地理定位伪装（0,0 表示不覆盖）
    latitude: float = 0.0
    longitude: float = 0.0
    geo_accuracy: float = 0.0
    # NetworkInformation 上报的网络类型
    connection_type: str = "wifi"
    # 是否用 CDP Emulation 原生覆盖屏幕/DPR（比 JS hook 更干净）
    native_metrics: bool = True

    # 运行时
    home_url: str = "https://www.google.com"
    created_at: float = field(default_factory=time.time)
    pid: Optional[int] = None
    status: str = "stopped"

    def to_dict(self) -> dict:
        return asdict(self)


def _read_all() -> List[dict]:
    if not os.path.exists(PROFILES_FILE):
        return []
    try:
        with open(PROFILES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write_all(items: List[dict]) -> None:
    tmp = PROFILES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp, PROFILES_FILE)


def load_profiles() -> List[Profile]:
    out = []
    for d in _read_all():
        try:
            out.append(Profile(**d))
        except TypeError:
            # 兼容旧字段：忽略未知键
            known = {f for f in Profile.__dataclass_fields__}
            out.append(Profile(**{k: v for k, v in d.items() if k in known}))
    return out


def save_profiles(profiles: List[Profile]) -> None:
    _write_all([p.to_dict() for p in profiles])


def get_profile(pid: str) -> Optional[Profile]:
    for p in load_profiles():
        if p.id == pid:
            return p
    return None


def upsert_profile(p: Profile) -> None:
    items = [x.to_dict() for x in load_profiles()]
    replaced = False
    for i, d in enumerate(items):
        if d.get("id") == p.id:
            items[i] = p.to_dict()
            replaced = True
            break
    if not replaced:
        items.append(p.to_dict())
    _write_all(items)


def delete_profile(pid: str) -> None:
    items = [d for d in _read_all() if d.get("id") != pid]
    _write_all(items)
