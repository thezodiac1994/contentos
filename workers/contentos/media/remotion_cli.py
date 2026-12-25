"""Run Remotion through pnpm with a resolved executable (Windows needs pnpm.cmd)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REMOTION_DIR = Path(__file__).resolve().parents[3] / "packages" / "remotion"

_PNPM_HINT = (
    "Install Node.js, then pnpm, then from the repository root run `pnpm install`. "
    "Windows (PowerShell): winget install OpenJS.NodeJS.LTS; reopen the terminal; "
    "npm install -g pnpm; cd <repo-root>; pnpm install; "
    "cd packages/remotion; pnpm exec remotion browser ensure"
)


def _which(names: tuple[str, ...]) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _looks_like_windows_path(value: str) -> bool:
    return (len(value) >= 2 and value[1] == ":" and value[0].isalpha()) or value.startswith("\\\\")


def _to_remotion_path(value: str) -> str:
    """Forward-slash absolute path. Serve URLs must be the bundle directory, not index.html."""
    return Path(value.replace("\\", "/")).resolve().as_posix()


def _is_path_like(value: str) -> bool:
    """Paths Remotion must not see with backslashes (absolute, UNC, or repo-relative ``data\\...``)."""
    if _looks_like_windows_path(value):
        return True
    return "\\" in value


def normalize_cli_arg(arg: str) -> str:
    """Remotion on Windows mishandles ``\\`` in serve URLs and file flags; use forward slashes."""
    if sys.platform != "win32":
        return arg
    if arg.startswith("--") and "=" in arg:
        key, value = arg.split("=", 1)
        if _is_path_like(value):
            return f"{key}={_to_remotion_path(value)}"
        return arg
    if _is_path_like(arg):
        return _to_remotion_path(arg)
    return arg


def pnpm_executable() -> str:
    """Absolute path to pnpm, including ``pnpm.cmd`` on Windows."""
    names = ("pnpm", "pnpm.cmd", "pnpm.exe") if sys.platform == "win32" else ("pnpm",)
    path = _which(names)
    if path is None:
        raise RuntimeError(f"pnpm is not on PATH. {_PNPM_HINT}")
    return path


def ensure_remotion_deps() -> None:
    if not REMOTION_DIR.is_dir():
        raise RuntimeError(f"Remotion package directory is missing: {REMOTION_DIR}")
    nodes = REMOTION_DIR / "node_modules"
    if not nodes.is_dir():
        raise RuntimeError(
            f"Remotion dependencies are not installed ({nodes} is missing). {_PNPM_HINT}"
        )
    node_names = ("node", "node.exe") if sys.platform == "win32" else ("node",)
    if _which(node_names) is None:
        raise RuntimeError(
            "node is not on PATH (pnpm needs it). "
            "Windows (PowerShell): winget install OpenJS.NodeJS.LTS, then reopen the terminal."
        )


def run(*args: str) -> None:
    """``pnpm exec remotion`` with dependency checks and a Windows-safe pnpm path."""
    ensure_remotion_deps()
    cmd = [pnpm_executable(), "exec", "remotion", *(normalize_cli_arg(a) for a in args)]
    try:
        proc = subprocess.run(cmd, cwd=REMOTION_DIR, capture_output=True, text=True)
    except FileNotFoundError as e:
        raise RuntimeError(f"Could not start Remotion ({cmd[0]!r}): {e}. {_PNPM_HINT}") from e
    if proc.returncode:
        detail = (proc.stderr or proc.stdout or "").strip()
        if len(detail) > 6000:
            detail = detail[-6000:]
        raise RuntimeError(
            f"Remotion exited {proc.returncode}: {' '.join(cmd)}\n{detail or '(no output from Remotion)'}"
        )