"""从本地面板触发的更新：

1. 把本地改动提交并推到 GitHub（main + tag）；
2. 在 GitHub Releases 里创建这一版，说明来自面板里填写的更新内容；
3. 只把相对上次部署变化的文件打包，scp 到服务器覆盖；
4. 同步上传的剧本 JSON，重启 botc 服务。

首次部署会发送一次全量 tracked 文件；之后发送 git diff 的增量文件。
服务器不需要能访问 GitHub。
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
import urllib.request
from datetime import date
from typing import Callable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_FILE = os.path.join(ROOT, ".deploy_base")
VERSION_FILE = os.path.join(ROOT, "VERSION")
CHANGELOG_FILE = os.path.join(ROOT, "CHANGELOG.md")
UPLOADS_DIR = os.path.join(ROOT, "data", "scripts", "uploads")

REMOTE = os.environ.get("BOTC_DEPLOY_SERVER", "root@192.144.172.119")
REMOTE_DIR = os.environ.get("BOTC_DEPLOY_DIR", "/opt/botc")
GITHUB_REPO = os.environ.get("BOTC_GITHUB_REPO", "songyanhui0812/botc-table")

Log = Callable[[str], None]


class DeployError(RuntimeError):
    pass


def _log_default(message: str) -> None:
    print(message, flush=True)


def _env() -> dict:
    env = dict(os.environ)
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    return env


def run(cmd: list[str], log: Log = _log_default, cwd: str = ROOT, timeout: int = 180, check: bool = True) -> subprocess.CompletedProcess:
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


def next_version(log: Log = _log_default) -> str:
    major, minor, patch = (int(x) for x in read_version().split("."))
    while True:
        patch += 1
        candidate = f"{major}.{minor}.{patch}"
        exists = subprocess.run(
            ["git", "rev-parse", "-q", "--verify", f"refs/tags/v{candidate}"],
            cwd=ROOT, capture_output=True, text=True, env=_env(),
        )
        if exists.returncode != 0:
            return candidate


def write_version(version: str) -> None:
    with open(VERSION_FILE, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(version + "\n")


def update_changelog(version: str, notes: str) -> None:
    with open(CHANGELOG_FILE, "r", encoding="utf-8") as fh:
        text = fh.read()
    entry = f"## v{version} — {date.today().isoformat()}\n\n{notes.strip()}\n\n---\n\n"
    marker = re_first_section_end(text)
    if marker >= 0:
        text = text[:marker] + entry + text[marker:]
    else:
        text = entry + text
    with open(CHANGELOG_FILE, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def re_first_section_end(text: str) -> int:
    """在第一个 ``---`` 分隔线之后插入新版本条目。"""
    marker = "\n---\n\n"
    at = text.find(marker)
    return at + len(marker) if at >= 0 else -1


def git_status() -> str:
    proc = subprocess.run(
        ["git", "status", "--porcelain"], cwd=ROOT, text=True, capture_output=True, env=_env()
    )
    return proc.stdout.strip()


def changed_files(base: str, head: str) -> tuple[list[str], list[str]]:
    proc = subprocess.run(
        ["git", "diff", "--name-status", "-z", base, head],
        cwd=ROOT, capture_output=True, text=True, env=_env(),
    )
    if proc.returncode != 0:
        raise DeployError("无法计算增量文件，请检查上次部署记录")
    parts = proc.stdout.split("\0")
    added: list[str] = []
    removed: list[str] = []
    i = 0
    while i < len(parts):
        status = parts[i]
        i += 1
        if not status:
            continue
        kind = status[0]
        if kind in ("R", "C"):
            if i + 1 >= len(parts):
                break
            old, new = parts[i], parts[i + 1]
            i += 2
            removed.append(old)
            added.append(new)
        else:
            if i >= len(parts):
                break
            path = parts[i]
            i += 1
            if kind == "D":
                removed.append(path)
            else:
                added.append(path)
    return added, removed


def _base_commit() -> str:
    try:
        with open(BASE_FILE, encoding="utf-8") as fh:
            base = fh.read().strip()
    except OSError:
        return ""
    if not base:
        return ""
    check = subprocess.run(
        ["git", "cat-file", "-e", f"{base}^{{commit}}"],
        cwd=ROOT, capture_output=True, text=True, env=_env(),
    )
    return base if check.returncode == 0 else ""


def current_head() -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True, env=_env(), check=True
    )
    return proc.stdout.strip()


def plan() -> dict:
    base = _base_commit()
    head = current_head()
    if base:
        added, removed = changed_files(base, head)
        mode = "增量"
    else:
        added, removed = [], []
        mode = "全量（首次）"
    return {
        "version": next_version(),
        "base": base,
        "head": head,
        "mode": mode,
        "added": added,
        "removed": removed,
    }


def _github_token() -> str:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        return token
    try:
        proc = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            text=True, capture_output=True, timeout=12, env=_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    for line in proc.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    return ""


def create_release(version: str, notes: str, log: Log) -> bool:
    token = _github_token()
    if not token:
        log("没有找到 GitHub token，跳过 Releases（tag 仍会推送）")
        return False
    data = json.dumps({
        "tag_name": f"v{version}",
        "name": f"v{version}",
        "body": notes.strip() or f"v{version}",
        "draft": False,
    }).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.github.com/repos/{GITHUB_REPO}/releases",
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "botc-panel-deploy",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            result = json.loads(response.read().decode("utf-8"))
        log(f"GitHub Release 已创建：{result.get('html_url', '')}")
        return True
    except Exception as exc:  # noqa: BLE001
        log(f"GitHub Release 创建失败（tag 已推送）：{exc}")
        return False


def _archive(paths: list[str] | None, out: str, log: Log) -> None:
    cmd = ["git", "archive", "--format=tar.gz", "-o", out, "HEAD"]
    if paths is not None:
        if not paths:
            return
        cmd.extend(["--"] + paths)
    run(cmd, log)


def _sync_uploads(log: Log, tmp: str) -> str:
    if not os.path.isdir(UPLOADS_DIR):
        return ""
    files = [name for name in os.listdir(UPLOADS_DIR) if os.path.isfile(os.path.join(UPLOADS_DIR, name))]
    if not files:
        return ""
    archive = os.path.join(tmp, "uploads.tar.gz")
    run(["tar", "-czf", archive, "-C", UPLOADS_DIR] + files, log)
    return archive


def remote_sync(plan_data: dict, log: Log) -> None:
    base = plan_data["base"]
    added = plan_data["added"]
    removed = plan_data["removed"]
    head = plan_data["head"]

    with tempfile.TemporaryDirectory(prefix="botc-deploy-") as tmp:
        archive = os.path.join(tmp, "update.tar.gz")
        full = not base
        if full:
            _archive(None, archive, log)
        elif added:
            _archive(added, archive, log)
        uploads = _sync_uploads(log, tmp)

        if not full and not added and not removed and not uploads:
            log("服务器已经是最新提交，跳过文件同步")
            return

        if os.path.exists(archive) and os.path.getsize(archive) > 0:
            run(["scp", "-q", archive, f"{REMOTE}:{REMOTE_DIR}/_update.tar.gz"], log, cwd=ROOT)
        if uploads:
            run(["scp", "-q", uploads, f"{REMOTE}:{REMOTE_DIR}/_uploads.tar.gz"], log, cwd=ROOT)

        commands = ["set -e", f"mkdir -p {shlex.quote(REMOTE_DIR)}", f"cd {shlex.quote(REMOTE_DIR)}"]
        if os.path.exists(archive) and os.path.getsize(archive) > 0:
            commands += ["tar -xzf _update.tar.gz", "rm -f _update.tar.gz"]
        if uploads:
            commands += [
                "mkdir -p data/scripts/uploads",
                "tar -xzf _uploads.tar.gz -C data/scripts/uploads",
                "rm -f _uploads.tar.gz",
            ]
        for path in removed:
            commands.append(f"rm -f {shlex.quote(path)}")
        commands += ["systemctl restart botc", "systemctl is-active botc"]
        ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=12", REMOTE, " && ".join(commands)]
        run(ssh, log, cwd=ROOT, timeout=180)

    with open(BASE_FILE, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(head + "\n")
    log(f"服务器已更新到 {head[:10]}（{plan_data['mode']}）")


def deploy(notes: str, log: Log = _log_default, dry_run: bool = False) -> dict:
    notes = (notes or "").strip()
    if not notes:
        raise DeployError("请填写本次更新内容")
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        raise DeployError("当前服务器不是开发机（找不到 .git），只能在本地面板执行更新")
    dirty = git_status()
    if not dirty:
        raise DeployError("本地没有需要提交的改动")

    info = plan()
    version = info["version"]
    log(f"准备发布 v{version}（{info['mode']}）")
    if dry_run:
        log(json.dumps(info, ensure_ascii=False, indent=2))
        return {"ok": True, "dryRun": True, **info}

    write_version(version)
    update_changelog(version, notes)
    run(["git", "add", "-A"], log)
    run(["git", "commit", "-m", f"release: v{version} — {notes[:60]}"], log)
    run(["git", "tag", "-a", f"v{version}", "-m", notes], log)
    run(["git", "push", "origin", "main"], log)
    run(["git", "push", "origin", f"v{version}"], log)
    create_release(version, notes, log)
    # 提交后重新算一次增量；这次 HEAD 才包含 VERSION/CHANGELOG
    sync_info = plan()
    remote_sync(sync_info, log)
    log(f"v{version} 更新完成")
    return {"ok": True, "version": version, **sync_info}
