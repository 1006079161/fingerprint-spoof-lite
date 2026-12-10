# -*- coding: utf-8 -*-
"""Chrome 进程的启动、停止与状态管理。"""
import os
import subprocess
import threading
import time
from typing import TYPE_CHECKING, Dict

from core.cdp import injection_loop
from core.fingerprint import build_chrome_args
from core.models import PROFILES_DIR, upsert_profile, save_profiles

if TYPE_CHECKING:
    from core.models import Profile

# 运行中的实例: id -> {proc, stop, thread, profile}
_RUNNING: Dict[str, dict] = {}
_LOCK = threading.Lock()


def _is_alive(pid: int) -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
            capture_output=True, text=True, timeout=5,
        ).stdout or ""
        return str(pid) in out
    except Exception:
        return False


def start_profile(p: "Profile") -> dict:
    with _LOCK:
        if p.id in _RUNNING and _is_alive(_RUNNING[p.id]["proc"].pid):
            return {"ok": False, "message": "该环境已在运行"}

        profile_dir = os.path.join(PROFILES_DIR, p.id)
        os.makedirs(profile_dir, exist_ok=True)
        args = build_chrome_args(p, profile_dir)

        proc = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        stop_ev = threading.Event()
        th = threading.Thread(target=injection_loop, args=(p, stop_ev), daemon=True)
        th.start()

        p.pid = proc.pid
        p.status = "running"
        upsert_profile(p)
        _RUNNING[p.id] = {"proc": proc, "stop": stop_ev, "thread": th, "profile": p}
        return {"ok": True, "pid": proc.pid, "port": p.port}


def stop_profile(p: "Profile") -> dict:
    with _LOCK:
        entry = _RUNNING.pop(p.id, None)
        if entry:
            entry["stop"].set()
            proc = entry["proc"]
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True, timeout=10,
                )
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        p.pid = None
        p.status = "stopped"
        upsert_profile(p)
        return {"ok": True}


def is_running(pid: str) -> bool:
    entry = _RUNNING.get(pid)
    return bool(entry and _is_alive(entry["proc"].pid))


def sync_status(profiles) -> None:
    """把已手动关闭的实例状态同步为 stopped。"""
    changed = False
    for p in profiles:
        if p.status == "running" and not is_running(p.id):
            p.status = "stopped"
            p.pid = None
            changed = True
    if changed:
        save_profiles(profiles)
