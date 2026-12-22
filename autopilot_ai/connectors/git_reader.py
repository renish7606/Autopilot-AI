"""Only fixed, non-interactive Git reads on an exact, trusted repository root."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from ..filename_matching import is_link
from ..policy import PathPolicy


def repository(policy: PathPolicy, configured: str) -> Path:
    requested = Path(configured) if configured else policy.approved_root
    if not requested.is_absolute() or ".." in requested.parts:
        raise ValueError("Choose an absolute repository path in an approved folder.")
    for index, root in enumerate(policy.approved_roots):
        if not requested.is_relative_to(root):
            continue
        path = policy.resolve(str(requested.relative_to(root)), index)
        if path != requested:
            raise ValueError("Repository must not be redirected.")
        validate_repo(path)
        return path
    raise ValueError("The repository is outside the currently approved folders.")


def validate_repo(path: Path) -> None:
    metadata = path / ".git"
    if not metadata.is_dir() or is_link(metadata) or path.resolve(strict=True) != path:
        raise ValueError("Select the root of an approved Git repository with its own .git directory.")
    for name in ("config", "objects", "refs", "HEAD", "index"):
        item = metadata / name
        if item.exists() and is_link(item):
            raise ValueError("Linked Git metadata is not supported.")


def inspect_git(path: Path, name: str, limit: int = 5) -> dict:
    validate_repo(path)
    git = shutil.which("git")
    if not git:
        raise ValueError("Install Git for Windows and restart AutoPilot.")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_LAZY_FETCH="1")
    base = [git, "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
            "-c", "core.untrackedCache=false", "-c", "color.ui=false", "-c", "protocol.allow=never",
            "--git-dir=" + str(path / ".git"), "--work-tree=" + str(path)]

    def read(*args: str) -> tuple[str, bool]:
        with tempfile.TemporaryFile() as stream:
            result = subprocess.run([*base, *args], cwd=path, stdin=subprocess.DEVNULL, stdout=stream,
                                    stderr=subprocess.DEVNULL, env=env, timeout=8,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                raise ValueError("Git could not read the repository. Check its ownership and commit history.")
            stream.seek(0)
            raw = stream.read(12001)
        return raw[:12000].decode("utf-8", errors="replace").strip(), len(raw) > 12000

    # Reject repository-defined executable filters and indirect configuration.
    config, clipped = read("config", "--local", "--no-includes", "--name-only", "--list")
    if clipped or any(key.lower().startswith(("filter.", "include.", "includeif.", "core.worktree", "extensions.partialclone"))
                      for key in config.splitlines()):
        raise ValueError("Repository uses unsupported filters, external configuration or a custom worktree.")
    if name == "mcp_git_status":
        text, cut = read("status", "--short", "--branch", "--ignore-submodules=all")
    elif name == "mcp_git_log":
        if not 1 <= limit <= 30:
            raise ValueError("Choose between 1 and 30 commits.")
        text, cut = read("log", "-n", str(limit), "--format=%h %as %s", "--no-show-signature")
    elif name == "mcp_git_diff":
        options = ("--no-ext-diff", "--no-textconv", "--ignore-submodules=all", "--no-color")
        work, a = read("diff", *options)
        staged, b = read("diff", "--cached", *options)
        text = f"Unstaged\n{work or 'No changes'}\n\nStaged\n{staged or 'No changes'}"
        cut = a or b
    else:
        raise ValueError("Unknown Git operation.")
    return {"repository": str(path), "text": text, "truncated": cut}
