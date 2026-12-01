#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地一键同步：抓 wiki -> 生成静态镜像 -> 推送到 GitHub。

在本机运行（用已安装的 Edge/Chromium 浏览器绕过 Cloudflare），
因此不需要 GitHub Actions。双击同目录的「一键同步.bat」即可。
"""
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))


def git_cmd(args, **kw):
    """Run git with the current session proxy (port changes between sessions)."""
    cmd = ["git"]
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:
        cmd += ["-c", "http.sslBackend=openssl",
                "-c", "http.proxy=" + proxy, "-c", "https.proxy=" + proxy]
    cmd += args
    return run(cmd, **kw)


def run(cmd, **kw):
    print("\n>>> " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=BASE, **kw)
    if r.returncode != 0:
        raise SystemExit("步骤失败，退出码 %d" % r.returncode)
    return r


def main():
    print("=" * 56)
    print(" PEST Wiki 镜像 · 本地一键同步")
    print("=" * 56)

    deps = os.path.join(BASE, ".deps")
    if not os.path.exists(deps):
        print("\n[0/3] 安装依赖（首次，约 10 秒）...")
        run([sys.executable, "-m", "pip", "install", "--quiet",
             "--target", deps, "playwright"])
    os.environ["PYTHONPATH"] = deps + os.pathsep + os.environ.get("PYTHONPATH", "")

    print("\n[1/3] 抓取 wiki 数据（浏览器过 Cloudflare 验证）...")
    run([sys.executable, "fetch_snapshot.py"])

    print("\n[2/3] 生成静态镜像...")
    env = dict(os.environ)
    env["PEST_SNAPSHOT"] = "snapshot.json"
    run([sys.executable, "build_mirror.py"], env=env)

    print("\n[3/3] 推送到 GitHub...")
    git_cmd(["add", "-A", "docs"])
    # 只有内容变化才提交
    chk = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=BASE)
    if chk.returncode == 0:
        print("内容无变化，无需提交。")
    else:
        git_cmd(["commit", "-m", "chore: sync mirror (local)"])
        git_cmd(["push", "-u", "origin", "main"])
    print("\n完成！稍等片刻访问 https://cannedpeach.github.io/pest-wiki-mirror/ 查看。")


if __name__ == "__main__":
    main()
