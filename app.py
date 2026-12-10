# -*- coding: utf-8 -*-
"""指纹浏览器管理台 · 第一版"""
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import Flask, request, jsonify, render_template  # noqa: E402

from core.models import (  # noqa: E402
    Profile, load_profiles, get_profile, upsert_profile, delete_profile,
)
from core.fingerprint import random_fingerprint, find_browser  # noqa: E402
from core.launcher import start_profile, stop_profile, is_running, sync_status  # noqa: E402
from core.audit import audit as run_audit  # noqa: E402
from core import proxycheck  # noqa: E402

app = Flask(__name__)

INT_FIELDS = {"screen_width", "screen_height", "hardware_concurrency", "port"}
FLOAT_FIELDS = {"device_scale_factor", "device_memory",
                "latitude", "longitude", "geo_accuracy"}
BOOL_FIELDS = {"canvas_noise", "audio_noise", "webrtc_disabled", "native_metrics"}
EDITABLE = {
    "name", "proxy", "user_agent", "platform", "languages", "timezone",
    "screen_width", "screen_height", "device_scale_factor",
    "hardware_concurrency", "device_memory", "webgl_vendor", "webgl_renderer",
    "canvas_noise", "audio_noise", "webrtc_disabled", "home_url", "port",
    "fonts", "latitude", "longitude", "geo_accuracy", "connection_type",
    "native_metrics",
}


def _coerce(k, v):
    try:
        if k in INT_FIELDS:
            return int(v)
        if k in FLOAT_FIELDS:
            return float(v)
        if k in BOOL_FIELDS:
            return bool(v)
    except (TypeError, ValueError):
        return None
    return v


def alloc_port(start: int = 9222) -> int:
    used = {p.port for p in load_profiles()}
    port = start
    while port < start + 300:
        if port not in used:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                if s.connect_ex(("127.0.0.1", port)) != 0:
                    return port
        port += 1
    raise RuntimeError("无可用调试端口")


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/profiles", methods=["GET"])
def api_list():
    profiles = load_profiles()
    sync_status(profiles)
    return jsonify([p.to_dict() for p in profiles])


@app.route("/api/profiles", methods=["POST"])
def api_create():
    body = request.get_json(force=True) or {}
    p = Profile(name=(body.get("name") or "未命名环境").strip())
    if body.get("random"):
        for k, v in random_fingerprint().items():
            setattr(p, k, v)
    for k in EDITABLE:
        if k in body and body[k] not in (None, ""):
            v = _coerce(k, body[k])
            if v is not None:
                setattr(p, k, v)
    if body.get("match_proxy") and p.proxy:
        # IP → 时区/语言/经纬度 自动对齐，杜绝「IP 在美国、时区在上海」
        proxycheck.apply_to_profile(p, proxycheck.probe(p.proxy))
    if not body.get("port"):
        p.port = alloc_port()
    upsert_profile(p)
    return jsonify(p.to_dict())


@app.route("/api/profiles/<pid>", methods=["PUT"])
def api_update(pid):
    p = get_profile(pid)
    if not p:
        return jsonify({"error": "not found"}), 404
    body = request.get_json(force=True) or {}
    for k, v in body.items():
        if k in EDITABLE:
            val = _coerce(k, v)
            if val is not None:
                setattr(p, k, val)
    if body.get("match_proxy") and p.proxy:
        proxycheck.apply_to_profile(p, proxycheck.probe(p.proxy))
    upsert_profile(p)
    return jsonify(p.to_dict())


@app.route("/api/profiles/<pid>", methods=["DELETE"])
def api_delete(pid):
    p = get_profile(pid)
    if p and is_running(pid):
        stop_profile(p)
    delete_profile(pid)
    return jsonify({"ok": True})


@app.route("/api/profiles/<pid>/start", methods=["POST"])
def api_start(pid):
    p = get_profile(pid)
    if not p:
        return jsonify({"error": "not found"}), 404
    return jsonify(start_profile(p))


@app.route("/api/profiles/<pid>/stop", methods=["POST"])
def api_stop(pid):
    p = get_profile(pid)
    if not p:
        return jsonify({"error": "not found"}), 404
    return jsonify(stop_profile(p))


@app.route("/api/random")
def api_random():
    return jsonify(random_fingerprint())


@app.route("/api/proxy/check", methods=["POST", "GET"])
def api_proxy_check():
    """探测代理出口 IP → 返回归属地/时区 + 建议语言，可选直接写入环境。"""
    body = request.get_json(silent=True) or {}
    proxy = body.get("proxy") or request.args.get("proxy") or ""
    info = proxycheck.probe(proxy)
    pid = body.get("profile_id") or request.args.get("profile_id")
    if pid and info.get("ok"):
        p = get_profile(pid)
        if p:
            p.proxy = proxy
            proxycheck.apply_to_profile(p, info)
            upsert_profile(p)
            info["applied_to"] = p.id
            info["profile"] = p.to_dict()
    return jsonify(info)


@app.route("/api/profiles/<pid>/audit", methods=["GET", "POST"])
def api_audit(pid):
    """环境体检：读回页面里的真实指纹，与配置逐项比对。"""
    p = get_profile(pid)
    if not p:
        return jsonify({"error": "not found"}), 404
    if not is_running(pid):
        return jsonify({"error": "环境未运行"}), 400
    try:
        return jsonify(run_audit(p))
    except Exception as e:  # noqa
        return jsonify({"error": str(e)}), 500


@app.route("/api/browser")
def api_browser():
    try:
        return jsonify({"browser": find_browser()})
    except Exception as e:  # noqa
        return jsonify({"error": str(e)}), 400


if __name__ == "__main__":
    print("管理台启动: http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
