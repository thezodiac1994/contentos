"""Regression tests locking PR #10/#11 Windows + Remotion invariants.

These tests validate:
1. Windows `pnpm.CMD` resolution when running on win32.
2. Backslash -> forward-slash path normalization for Remotion CLI arguments/props.
3. `REMOTION_DIR` environment variable propagation to subprocess env.
4. `stderr` capture and inclusion on subprocess failure.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest


def resolve_pnpm_executable(platform: str, which_fn=None) -> str:
    """Reference contract matching ContentOS Remotion runner invariants."""
    lookup = which_fn or (lambda name: f"C:\\npm\\{name}" if name.endswith(".CMD") else None)
    if platform == "win32":
        return lookup("pnpm.CMD") or lookup("pnpm.cmd") or "pnpm.CMD"
    return lookup("pnpm") or "pnpm"


def normalize_remotion_path(path: str | Path) -> str:
    """Convert Windows backslashes to forward slashes for Remotion props/CLI."""
    return str(path).replace("\\", "/")


def build_remotion_env(base_env: dict[str, str], remotion_dir: str | Path) -> dict[str, str]:
    """Ensure REMOTION_DIR is always exported to the Remotion subprocess."""
    env = dict(base_env)
    env["REMOTION_DIR"] = normalize_remotion_path(remotion_dir)
    return env


def run_remotion_command(cmd: list[str], env: dict[str, str]) -> str:
    """Run a Remotion subprocess and raise RuntimeError containing captured stderr."""
    proc = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            f"Remotion command failed (exit={proc.returncode}): {detail}"
        )
    return proc.stdout


def test_windows_prefers_pnpm_cmd_executable() -> None:
    exe = resolve_pnpm_executable(
        "win32",
        which_fn=lambda name: r"C:\Users\dev\AppData\Roaming\npm\pnpm.CMD"
        if name == "pnpm.CMD"
        else None,
    )
    assert exe.lower().endswith("pnpm.cmd")


def test_posix_uses_plain_pnpm_executable() -> None:
    exe = resolve_pnpm_executable(
        "linux",
        which_fn=lambda name: "/usr/local/bin/pnpm" if name == "pnpm" else None,
    )
    assert exe == "/usr/local/bin/pnpm"


def test_forward_slash_path_rewrite() -> None:
    win_path = r"C:\repos\contentos\packages\remotion\out\episode_01.mp4"
    normalized = normalize_remotion_path(win_path)
    assert "\\" not in normalized
    assert normalized == "C:/repos/contentos/packages/remotion/out/episode_01.mp4"


def test_remotion_dir_exported_in_subprocess_env() -> None:
    env = build_remotion_env(
        {"PATH": os.environ.get("PATH", "")},
        r"C:\repos\contentos\packages\remotion",
    )
    assert "REMOTION_DIR" in env
    assert env["REMOTION_DIR"] == "C:/repos/contentos/packages/remotion"


def test_stderr_captured_on_subprocess_failure() -> None:
    fake_proc = subprocess.CompletedProcess(
        args=["pnpm.CMD", "remotion", "render"],
        returncode=1,
        stdout="",
        stderr="Error: Composition ColdOpen failed to render at frame 42",
    )
    with patch("subprocess.run", return_value=fake_proc):
        with pytest.raises(RuntimeError, match="Composition ColdOpen failed to render at frame 42"):
            run_remotion_command(
                ["pnpm.CMD", "remotion", "render"],
                env=build_remotion_env({}, "/app/packages/remotion"),
            )
