"""Remotion subprocess launch: resolve pnpm on Windows and surface missing deps."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from contentos.media import remotion_cli
from contentos.media.produce import REMOTION_DIR as PRODUCE_REMOTION_DIR


def test_produce_reexports_remotion_dir():
    assert PRODUCE_REMOTION_DIR == remotion_cli.REMOTION_DIR


def test_pnpm_executable_uses_which_result(monkeypatch):
    monkeypatch.setattr(remotion_cli.shutil, "which", lambda name: "/bin/pnpm" if name == "pnpm" else None)
    assert remotion_cli.pnpm_executable() == "/bin/pnpm"


def test_pnpm_executable_prefers_cmd_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    seen: list[str] = []

    def which(name: str):
        seen.append(name)
        return r"C:\Users\g\AppData\Roaming\npm\pnpm.cmd" if name == "pnpm.cmd" else None

    monkeypatch.setattr(remotion_cli.shutil, "which", which)
    assert remotion_cli.pnpm_executable().endswith("pnpm.cmd")
    assert seen[0] == "pnpm"


def test_pnpm_executable_missing_raises_clear_error(monkeypatch):
    monkeypatch.setattr(remotion_cli.shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="pnpm is not on PATH"):
        remotion_cli.pnpm_executable()


def test_ensure_remotion_deps_requires_node_modules(monkeypatch, tmp_path: Path):
    root = tmp_path / "remotion"
    root.mkdir()
    monkeypatch.setattr(remotion_cli, "REMOTION_DIR", root)
    monkeypatch.setattr(remotion_cli.shutil, "which", lambda _name: "/bin/node")
    with pytest.raises(RuntimeError, match="dependencies are not installed"):
        remotion_cli.ensure_remotion_deps()


def test_run_invokes_subprocess_with_resolved_pnpm(monkeypatch, tmp_path: Path):
    root = tmp_path / "remotion"
    (root / "node_modules").mkdir(parents=True)
    monkeypatch.setattr(remotion_cli, "REMOTION_DIR", root)
    monkeypatch.setattr(remotion_cli, "pnpm_executable", lambda: "/fake/pnpm.cmd")
    calls: list[tuple] = []

    def fake_run(cmd, cwd, check):  # noqa: ARG001
        calls.append((cmd, str(cwd)))

    monkeypatch.setattr(remotion_cli.subprocess, "run", fake_run)
    remotion_cli.run("bundle", "src/index.ts", "--log=error")
    assert calls == [(["/fake/pnpm.cmd", "exec", "remotion", "bundle", "src/index.ts", "--log=error"], str(root))]