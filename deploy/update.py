"""服务器端「更新服务器」：从 GitHub 拉取 main，然后重启 botc。

支持两种服务器形态：
* systemd：直接 fetch/reset + systemctl restart；
* Docker：容器里没有 systemd，只写 /trigger/update，由宿主机上的
  botc-update.timer 拉取、重建容器并重启。

这个按钮的语义是**服务器自己拉取**，不是从本地开发机提交/推送/发版。
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import time
from typing import Callable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION_FILE = os.path.join(ROOT, "VERSION")

Log = Callable[[str], None]


class DeployError(RuntimeError):
    pass


def _log_default(message: str) -> None:
    print(message, flush=True)


def _env() -> dict:
    env = dict(os.environ)
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    return env


def run(cmd: list[str], log: Log = _log_default, cwd: str = ROOT, timeout: int = 120, check: bool = True) -> subprocess.CompletedProcess:
    log("$ " + " ".join(shlex.quote(part) for part in cmd))
    proc = subprocess.run(
        cmd, cwd=cwd, text=True, capture_output=True, timeout=timeout, env=_env()
    )
    for stream in (proc.stdout, proc.stderr):
        for line in (stream or "").splitlines():
            if line.strip():
                log(line.rstrip())
    if check and proc.returncode != 0:
        raise DeployError(f"命令失败（{proc.returncode}）：{' '.join(cmd)}")
    return proc


def read_version() -> str:
    with open(VERSION_FILE, encoding="utf-8") as fh:
        return fh.read().strip() or "0.1.0"


def git_rev(ref: str) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", ref], cwd=ROOT, text=True, capture_output=True, env=_env()
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def is_git_repo() -> bool:
    return os.path.isdir(os.path.join(ROOT, ".git"))


def plan() -> dict:
    head = git_rev("HEAD")
    remote = git_rev("origin/main")
    return {
        "head": head,
        "remote": remote,
        "changed": bool(remote and head != remote),
        "version": read_version(),
    }


def server_update(log: Log = _log_default, dry_run: bool = False) -> dict:
    """Docker 写触发器；systemd 则 fetch/reset + 延迟重启 botc。"""
    if os.environ.get("BOTC_DOCKER") == "1":
        trigger = os.environ.get("BOTC_TRIGGER", "/trigger/update")
        parent = os.path.dirname(trigger)
        if not os.path.isdir(parent):
            raise DeployError("Docker 更新触发器目录没有挂载：/trigger")
        if dry_run:
            return {"ok": True, "dryRun": True, "docker": True, "trigger": trigger}
        with open(trigger, "w", encoding="utf-8") as fh:
            fh.write(str(time.time()) + "\n")
        log(f"已写入 Docker 更新触发器：{trigger}")
        return {
            "ok": True,
            "docker": True,
            "version": read_version(),
            "trigger": trigger,
            "restarting": True,
        }

    if not is_git_repo():
        raise DeployError("当前目录不是 git 仓库，无法从 GitHub 拉取")
    if os.name == "nt" or not shutil.which("systemctl"):
        raise DeployError("更新服务器只能在部署的 Linux 服务器面板使用；本地请先 push 到 GitHub")

    run(["git", "fetch", "origin", "main", "--prune"], log)
    target = git_rev("origin/main")
    if not target:
        raise DeployError("拉取不到 origin/main")
    if dry_run:
        return {"ok": True, "dryRun": True, "target": target, "version": read_version()}

    run(["git", "reset", "--hard", "origin/main"], log)
    version = read_version()
    commit = git_rev("--short") or target[:7]
    # 不能在请求线程里直接 systemctl restart（会把自己杀掉，响应发不出去）。
    # 起一个脱离会话的 shell，3 秒后再重启服务。
    subprocess.Popen(
        ["bash", "-c", "sleep 3; systemctl restart botc"],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    log(f"已拉取 main（{commit}），3 秒后重启 botc")
    return {
        "ok": True,
        "version": version,
        "commit": commit,
        "target": target,
        "restarting": True,
    }
