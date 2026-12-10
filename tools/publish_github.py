#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一键把本仓库发布到 GitHub（创建仓库 + 修正作者身份 + 推送 + 校验）。

设计要点：
- Token 只从命令行 / 环境变量 / 本地 .gh_token 文件读取，**绝不写入 .git/config**。
- 推送时把 token 放在一次性 URL 里，不落地到任何持久化配置。
- 自动覆盖 .gitconfig 里可能失效的 github.com 专属代理，只用本次指定的代理。
- 仓库已存在（422）时直接续推，可安全重复执行。

用法：
    set GITHUB_TOKEN=ghp_xxx            # Windows cmd
    python tools/publish_github.py --repo fingerprint-spoof-lite --public

    # 或把 token 写进 .gh_token（已在 .gitignore 中忽略）
    python tools/publish_github.py
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN_FILE = os.path.join(ROOT, ".gh_token")
API = "https://api.github.com"
DEFAULT_REPO = "fingerprint-spoof-lite"
DEFAULT_PROXY = ""


def die(msg: str, code: int = 1):
    print("✗ " + msg, file=sys.stderr)
    sys.exit(code)


def ok(msg: str):
    print("✓ " + msg)


def read_token(args) -> str:
    tok = (args.token or "").strip()
    if tok:
        return tok
    for key in ("GITHUB_TOKEN", "GH_TOKEN", "GITHUB_PAT"):
        v = (os.environ.get(key) or "").strip()
        if v:
            return v
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "r", encoding="utf-8") as f:
            v = f.read().strip()
        if v:
            return v
    die(
        "未找到 GitHub Token。三选一：\n"
        "  1) set GITHUB_TOKEN=ghp_xxx  然后重跑\n"
        "  2) 把 token 写入 %s（该文件已被 .gitignore 忽略）\n"
        "  3) 直接加参数 --token ghp_xxx\n"
        "Token 权限：classic 勾 repo；或 fine-grained 勾 Administration: Read/Write + Contents: Read/Write"
        % TOKEN_FILE
    )


def opener_for(proxy: str):
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def api(token: str, method: str, path: str, body=None, proxy: str = ""):
    url = API + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "publish-github-script")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with opener_for(proxy).open(req, timeout=30) as r:
            raw = r.read().decode("utf-8")
            return r.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"message": raw[:300]}
        return e.code, payload
    except Exception as e:  # 网络层
        die("访问 GitHub API 失败：%s\n（若是网络问题，加 --proxy http://127.0.0.1:10808）" % e)


def run(cmd, cwd=ROOT, tolerate=False):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode != 0 and not tolerate:
        die("命令失败：%s\n%s%s" % (" ".join(cmd), p.stdout, p.stderr))
    return p


def git(args, proxy: str, tolerate=False):
    """统一带上代理覆盖，绕开 .gitconfig 里失效的 github 专属代理。"""
    cmd = ["git"]
    if proxy:
        cmd += ["-c", "http.proxy=" + proxy, "-c", "https.proxy=" + proxy,
                "-c", "http.https://github.com.proxy=" + proxy]
    return run(cmd + args, tolerate=tolerate)


def main():
    ap = argparse.ArgumentParser(description="发布本仓库到 GitHub")
    ap.add_argument("--repo", default=DEFAULT_REPO, help="仓库名，默认 %s" % DEFAULT_REPO)
    ap.add_argument("--token", default="", help="GitHub PAT（也可用环境变量或 .gh_token）")
    ap.add_argument("--proxy", default=os.environ.get("PUBLISH_PROXY", DEFAULT_PROXY),
                    help="访问 GitHub 用代理，例如 http://127.0.0.1:10808")
    ap.add_argument("--private", action="store_true", help="建私有仓库（默认公开）")
    ap.add_argument("--description",
                    default="轻量版浏览器指纹伪装工作台：本地 Chrome 内核 + CDP，"
                            "不编译内核也能隔离环境与伪装指纹")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--dry-run", action="store_true", help="只做本地检查，不联网")
    args = ap.parse_args()

    # 0) 本地健康检查
    if run(["git", "rev-parse", "--is-inside-work-tree"], tolerate=True).returncode != 0:
        die("当前目录不是 git 仓库：%s" % ROOT)
    head = run(["git", "rev-parse", "--short", "HEAD"]).stdout.strip()
    dirty = run(["git", "status", "--porcelain"]).stdout.strip()
    ok("本地仓库就绪，HEAD=%s" % head)
    if dirty:
        print("  ! 有未提交改动，将不会被发布：")
        for line in dirty.splitlines()[:10]:
            print("    " + line)

    files = run(["git", "ls-files"]).stdout.split()
    ok("待发布文件 %d 个" % len(files))
    leaked = [f for f in files if f.endswith((".gh_token",)) or "profiles.json" in f]
    if leaked:
        die("仓库里包含不应公开的文件：%s" % leaked)

    if args.dry_run:
        ok("dry-run 结束：本地检查通过，未联网")
        print("\n下一步去掉 --dry-run 并配置 token 即可真正发布。")
        return

    token = read_token(args)

    # 1) 校验 token 与账号
    status, me = api(token, "GET", "/user", proxy=args.proxy)
    if status != 200:
        die("Token 无效或无权限（HTTP %s）：%s" % (status, me.get("message")))
    login = me.get("login") or ""
    uid = me.get("id") or 0
    ok("已认证：%s（%s）" % (login, me.get("name") or "无昵称"))

    # 2) 创建仓库（已存在则续推）
    body = {"name": args.repo, "description": args.description,
            "private": bool(args.private), "has_issues": True,
            "has_wiki": False, "has_projects": False, "auto_init": False}
    status, repo = api(token, "POST", "/user/repos", body, proxy=args.proxy)
    if status == 201:
        ok("仓库已创建：%s" % repo.get("html_url"))
    elif status == 422:
        print("  · 仓库已存在，直接续推")
        status2, repo = api(token, "GET", "/repos/%s/%s" % (login, args.repo), proxy=args.proxy)
        if status2 != 200:
            die("无法访问已有仓库：%s" % repo.get("message"))
    else:
        die("创建仓库失败（HTTP %s）：%s" % (status, repo.get("message")))

    repo_url = repo.get("html_url") or "https://github.com/%s/%s" % (login, args.repo)
    default_branch = repo.get("default_branch") or args.branch

    # 3) 作者身份改成真实 GitHub 账号（noreply 邮箱，避免暴露私人邮箱）
    email = "%d+%s@users.noreply.github.com" % (uid, login) if uid else \
        "%s@users.noreply.github.com" % login
    run(["git", "config", "user.name", login])
    run(["git", "config", "user.email", email])
    ok("提交作者：%s <%s>" % (login, email))

    # 4) 分支名对齐
    run(["git", "branch", "-M", args.branch], tolerate=True)

    # 5) 设置 remote（不含 token，便于你日后用凭据管理器推送）
    clean_url = "https://github.com/%s/%s.git" % (login, args.repo)
    if run(["git", "remote", "get-url", "origin"], tolerate=True).returncode == 0:
        run(["git", "remote", "set-url", "origin", clean_url])
    else:
        run(["git", "remote", "add", "origin", clean_url])

    # 6) 推送：token 只出现在这一次性 URL 里，不写进任何配置
    push_url = "https://%s:%s@github.com/%s/%s.git" % (login, token, login, args.repo)
    print("\n推送中…（首次推送会传全部历史）")
    p = git(["push", push_url, "HEAD:%s" % default_branch, "--force-with-lease"],
            proxy=args.proxy, tolerate=True)
    if p.returncode != 0:
        # 空仓库首次推送时 --force-with-lease 可能报错，退回普通推送
        p = git(["push", push_url, "HEAD:%s" % default_branch], proxy=args.proxy, tolerate=True)
    if p.returncode != 0:
        die("推送失败：\n%s\n%s\n（若为网络问题，加 --proxy 参数）"
            % (p.stdout.strip(), p.stderr.strip()))
    ok("推送完成")

    # 7) 远端校验
    status, info = api(token, "GET", "/repos/%s/%s" % (login, args.repo), proxy=args.proxy)
    if status == 200:
        ok("远端仓库：%s（%s，默认分支 %s）"
           % (info.get("html_url"), "私有" if info.get("private") else "公开",
              info.get("default_branch")))
    status, commits = api(token, "GET", "/repos/%s/%s/commits?per_page=1" % (login, args.repo),
                          proxy=args.proxy)
    if status == 200 and isinstance(commits, list) and commits:
        local_head = run(["git", "rev-parse", "HEAD"]).stdout.strip()
        remote_head = commits[0].get("sha", "")
        if local_head == remote_head:
            ok("提交校验一致：%s" % remote_head[:7])
        else:
            print("  ! 远端 HEAD=%s 与本地 %s 不一致，请检查" % (remote_head[:7], local_head[:7]))

    print("\n仓库地址：%s" % repo_url)
    print("克隆：git clone %s" % clean_url)
    print("提示：token 未被写入任何文件；如需撤销，去 GitHub 设置里删除该 token 即可。")


if __name__ == "__main__":
    main()
