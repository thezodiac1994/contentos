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


def test_normalize_cli_arg_maps_bundle_dir_to_forward_slashes_on_windows(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(sys, "platform", "win32")
    bundle = tmp_path / "bundles" / "abc"
    bundle.mkdir(parents=True)
    (bundle / "index.html").write_text("<html></html>", encoding="utf-8")
    normalized = remotion_cli.normalize_cli_arg(str(bundle))
    assert normalized.endswith("bundles/abc")
    assert "\\" not in normalized


def test_normalize_cli_arg_maps_relative_data_bundle_on_windows(monkeypatch):
    """Production passes ``str(Path('data/objects/bundles/hash'))``; backslashes break Remotion's argv parsing."""
    monkeypatch.setattr(sys, "platform", "win32")
    normalized = remotion_cli.normalize_cli_arg(r"data\objects\bundles\f061cc676c09")
    assert normalized.endswith("data/objects/bundles/f061cc676c09")
    assert "\\" not in normalized


def test_normalize_cli_arg_forward_slashes_props_path_on_windows(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(remotion_cli, "_looks_like_windows_path", lambda _value: True)
    props = tmp_path / "props.json"
    props.write_text("{}", encoding="utf-8")
    assert remotion_cli.normalize_cli_arg(f"--props={props}") == f"--props={props.resolve().as_posix()}"


def test_run_invokes_subprocess_with_resolved_pnpm(monkeypatch, tmp_path: Path):
    root = tmp_path / "remotion"
    (root / "node_modules").mkdir(parents=True)
    monkeypatch.setattr(remotion_cli, "REMOTION_DIR", root)
    monkeypatch.setattr(remotion_cli, "pnpm_executable", lambda: "/fake/pnpm.cmd")
    calls: list[tuple] = []

    class Ok:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, cwd, **kwargs):  # noqa: ARG001
        calls.append((cmd, str(cwd), kwargs))
        return Ok()

    monkeypatch.setattr(remotion_cli.subprocess, "run", fake_run)
    remotion_cli.run("bundle", "src/index.ts", "--log=error")
    assert calls[0][0] == ["/fake/pnpm.cmd", "exec", "remotion", "bundle", "src/index.ts", "--log=error"]
    assert calls[0][2]["capture_output"] is True


def test_run_raises_runtime_error_with_remotion_stderr(monkeypatch, tmp_path: Path):
    root = tmp_path / "remotion"
    (root / "node_modules").mkdir(parents=True)
    monkeypatch.setattr(remotion_cli, "REMOTION_DIR", root)
    monkeypatch.setattr(remotion_cli, "pnpm_executable", lambda: "/fake/pnpm")

    class Proc:
        returncode = 1
        stdout = ""
        stderr = "Composition not found"

    monkeypatch.setattr(remotion_cli.subprocess, "run", lambda *a, **k: Proc())
    with pytest.raises(RuntimeError, match="Composition not found"):
        remotion_cli.run("render", "src/index.ts", "LongForm", "out.mp4")