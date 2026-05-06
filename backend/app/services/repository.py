from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from ..config import get_settings

GITHUB_RE = re.compile(r"^https://github\.com/([^/\s]+)/([^/\s#?]+?)(?:\.git)?/?$")


class RepositoryError(RuntimeError):
    pass


def normalize_repo_url(url: str) -> tuple[str, str]:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or parsed.netloc.lower() != "github.com":
        raise RepositoryError("只支持 GitHub HTTPS 仓库地址，例如 https://github.com/owner/repo")
    clean = f"https://github.com{parsed.path}".rstrip("/")
    match = GITHUB_RE.match(clean)
    if not match:
        raise RepositoryError("GitHub 仓库地址格式不正确")
    owner, repo = match.groups()
    repo = repo.removesuffix(".git")
    normalized = f"https://github.com/{owner}/{repo}"
    repo_key = f"{owner.lower()}/{repo.lower()}"
    return normalized, repo_key


def project_id_for(repo_key: str) -> str:
    return hashlib.sha256(repo_key.encode("utf-8")).hexdigest()[:16]


def repo_dir_for(project_id: str) -> Path:
    return get_settings().data_dir / "repos" / project_id


def clone_or_update(repo_url: str, project_id: str) -> Path:
    target = repo_dir_for(project_id)
    if (target / ".git").exists():
        _git(["fetch", "--depth", "1", "origin"], cwd=target)
        _git(["reset", "--hard", "origin/HEAD"], cwd=target)
        return target

    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    _git(["clone", "--depth", "1", repo_url, str(target)], cwd=target.parent)
    return target


def _git(args: list[str], cwd: Path) -> None:
    env = os.environ.copy()
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    result = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RepositoryError(detail or "git 命令执行失败")
