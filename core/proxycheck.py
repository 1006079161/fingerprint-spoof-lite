# -*- coding: utf-8 -*-
"""代理探测：查出口 IP 的归属地/时区，并给出与之匹配的语言建议。

这是「参数级」方案里最容易踩雷的一环 —— 指纹再完美，IP 在美国而时区写死
Asia/Shanghai，等于自己举手。所以代理一旦确定，时区/语言/经纬度必须跟着 IP 走。

实现上用系统 curl：它对 http / socks5 / socks5h 全支持，且 Windows 10+ 自带。
"""
import json
import subprocess
from typing import Dict, Optional

# 国家码 -> 常用语言标签（只覆盖跨境业务高频地区）
LANG_BY_COUNTRY = {
    "US": "en-US,en", "GB": "en-GB,en", "CA": "en-CA,en", "AU": "en-AU,en",
    "DE": "de-DE,de", "FR": "fr-FR,fr", "ES": "es-ES,es", "IT": "it-IT,it",
    "NL": "nl-NL,nl", "RU": "ru-RU,ru", "BR": "pt-BR,pt", "MX": "es-MX,es",
    "JP": "ja-JP,ja", "KR": "ko-KR,ko", "SG": "en-SG,en", "MY": "ms-MY,ms",
    "TH": "th-TH,th", "VN": "vi-VN,vi", "ID": "id-ID,id", "PH": "en-PH,en",
    "IN": "en-IN,en", "AE": "ar-AE,ar", "SA": "ar-SA,ar", "TR": "tr-TR,tr",
    "CN": "zh-CN,zh", "HK": "zh-HK,zh-Hant,en", "TW": "zh-TW,zh-Hant",
    "PL": "pl-PL,pl", "SE": "sv-SE,sv", "CH": "de-CH,de", "ZA": "en-ZA,en",
}


def _curl(args: list, timeout: float = 25.0) -> Optional[str]:
    try:
        out = subprocess.run(
            ["curl", "-sS", "-m", str(int(timeout))] + args,
            capture_output=True, text=True, timeout=timeout + 3,
            encoding="utf-8", errors="replace",
        )
        if out.returncode != 0:
            return None
        body = (out.stdout or "").strip()
        return body or None
    except Exception:
        return None


def _normalize(proxy: str) -> str:
    p = (proxy or "").strip()
    if not p:
        return ""
    if "://" not in p:
        p = "http://" + p
    # socks5 用 socks5h，让 DNS 也走代理（否则可能泄漏本地 DNS）
    if p.lower().startswith("socks5://"):
        p = "socks5h://" + p[len("socks5://"):]
    return p


def probe(proxy: str = "", timeout: float = 20.0) -> Dict:
    """通过（或不通过）代理查询出口 IP。返回统一结构，失败时 ok=False。"""
    px = _normalize(proxy)
    base = ["-x", px] if px else []

    # 主源：ipinfo.io（带 timezone / loc）
    body = _curl(base + ["https://ipinfo.io/json"], timeout)
    if body:
        try:
            d = json.loads(body)
            loc = (d.get("loc") or "").split(",")
            cc = (d.get("country") or "").upper()
            return {
                "ok": True,
                "source": "ipinfo.io",
                "ip": d.get("ip"),
                "country": cc,
                "city": d.get("city") or "",
                "region": d.get("region") or "",
                "timezone": d.get("timezone") or "",
                "lat": float(loc[0]) if len(loc) == 2 else None,
                "lon": float(loc[1]) if len(loc) == 2 else None,
                "org": d.get("org") or "",
                "languages": LANG_BY_COUNTRY.get(cc, ""),
                "proxy": px,
            }
        except Exception:
            pass

    # 备源：ip-api.com
    body = _curl(base + ["http://ip-api.com/json/?fields=status,country,countryCode,"
                         "regionName,city,timezone,lat,lon,query,isp"], timeout)
    if body:
        try:
            d = json.loads(body)
            if d.get("status") == "success":
                cc = (d.get("countryCode") or "").upper()
                return {
                    "ok": True,
                    "source": "ip-api.com",
                    "ip": d.get("query"),
                    "country": cc,
                    "city": d.get("city") or "",
                    "region": d.get("regionName") or "",
                    "timezone": d.get("timezone") or "",
                    "lat": d.get("lat"),
                    "lon": d.get("lon"),
                    "org": d.get("isp") or "",
                    "languages": LANG_BY_COUNTRY.get(cc, ""),
                    "proxy": px,
                }
            return {"ok": False, "proxy": px, "error": d.get("message") or "查询失败"}
        except Exception:
            pass

    return {"ok": False, "proxy": px,
            "error": "代理不可达或查询超时（curl 无响应）"}


def apply_to_profile(p, info: Dict) -> bool:
    """把探测到的地理信息写进 profile，返回是否有改动。"""
    if not info.get("ok"):
        return False
    changed = False
    tz = info.get("timezone") or ""
    if tz and getattr(p, "timezone", "") != tz:
        p.timezone = tz
        changed = True
    langs = info.get("languages") or ""
    if langs and getattr(p, "languages", "") != langs:
        p.languages = langs
        changed = True
    lat, lon = info.get("lat"), info.get("lon")
    if lat is not None and lon is not None:
        if float(getattr(p, "latitude", 0.0) or 0.0) != float(lat):
            p.latitude = float(lat)
            p.longitude = float(lon)
            p.geo_accuracy = 50.0
            changed = True
    return changed
