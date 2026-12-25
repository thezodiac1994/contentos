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
    cmd = [pnpm_executable(), "exec", "remotion", *args]
    try:
        subprocess.run(cmd, cwd=REMOTION_DIR, check=True)
    except FileNotFoundError as e:
        raise RuntimeError(f"Could not start Remotion ({cmd[0]!r}): {e}. {_PNPM_HINT}") from e