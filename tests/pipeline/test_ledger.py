"""Font ledger lookup: Windows registry path vs fontconfig on Linux."""
import sys
import types
from pathlib import Path

import pytest

from contentos.pipeline import ledger
from contentos.pipeline.machine import ProvenanceError

_REG_PATH = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
_HKLM = 1
_HKCU = 2


def _patch_winreg(monkeypatch, open_key):
    monkeypatch.setitem(
        sys.modules,
        "winreg",
        types.SimpleNamespace(
            HKEY_LOCAL_MACHINE=_HKLM,
            HKEY_CURRENT_USER=_HKCU,
            OpenKey=open_key,
            QueryInfoKey=lambda key: key.QueryInfoKey(),
            EnumValue=lambda key, index: key.EnumValue(index),
        ),
    )


class _FakeRegKey:
    def __init__(self, values: list[tuple[str, str, int]]):
        self._values = values

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def QueryInfoKey(self):
        return (0, len(self._values), 0, 0, 0, 0)

    def EnumValue(self, index: int):
        return self._values[index]


def test_font_file_on_win32_uses_registry_lookup(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    inter = Path(r"C:\Windows\Fonts\Inter-Regular.otf")
    calls: list[str] = []

    def fake_windows(name: str):
        calls.append(name)
        if name == "Inter":
            return name, inter
        return None

    def fail_fc_match(_name: str):
        raise AssertionError("fc-match must not run on Windows")

    monkeypatch.setattr(ledger, "_font_file_windows", fake_windows)
    monkeypatch.setattr(ledger, "_font_file_fc_match", fail_fc_match)

    assert ledger._font_file("Inter") == ("Inter", inter)
    assert calls == ["Inter"]


def test_font_file_on_win32_falls_back_to_inter(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    inter = Path(r"C:\Windows\Fonts\Inter-Regular.otf")

    def fake_windows(name: str):
        if name == "Inter":
            return name, inter
        return None

    monkeypatch.setattr(ledger, "_font_file_windows", fake_windows)
    monkeypatch.setattr(ledger, "_font_file_fc_match", lambda _: pytest.fail("fc-match must not run"))

    assert ledger._font_file("Missing Custom") == ("Inter", inter)


def test_font_file_on_win32_raises_when_nothing_installed(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ledger, "_font_file_windows", lambda _n: None)
    monkeypatch.setattr(ledger, "_font_file_fc_match", lambda _: pytest.fail("fc-match must not run"))

    with pytest.raises(ProvenanceError, match="fallback font Inter"):
        ledger._font_file("Missing Custom")


@pytest.mark.skipif(sys.platform == "win32", reason="Linux fontconfig path")
def test_font_file_on_linux_uses_fc_match(monkeypatch):
    dejavu = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")

    def fake_fc_match(name: str):
        if name == "DejaVu Sans":
            return name, dejavu
        return None

    def fail_windows(_name: str):
        raise AssertionError("Windows lookup must not run on Linux")

    monkeypatch.setattr(ledger, "_font_file_fc_match", fake_fc_match)
    monkeypatch.setattr(ledger, "_font_file_windows", fail_windows)

    assert ledger._font_file("DejaVu Sans") == ("DejaVu Sans", dejavu)


def test_font_file_windows_prefers_hklm_over_hkcu(monkeypatch, tmp_path):
    system_fonts = tmp_path / "Fonts"
    system_fonts.mkdir()
    hklm_font = system_fonts / "Inter-Regular.otf"
    hklm_font.write_bytes(b"hklm")
    user_fonts = tmp_path / "UserFonts"
    user_fonts.mkdir()
    (user_fonts / "Inter-Regular.ttf").write_bytes(b"hkcu")

    def open_key(hkey, path):
        assert path == _REG_PATH
        if hkey == _HKLM:
            return _FakeRegKey([("Inter Regular (TrueType)", "Inter-Regular.otf", 1)])
        if hkey == _HKCU:
            return _FakeRegKey([("Inter (TrueType)", "Inter-Regular.ttf", 1)])
        raise OSError("unexpected hive")

    _patch_winreg(monkeypatch, open_key)
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))

    assert ledger._font_file_windows("Inter") == ("Inter", hklm_font)


def test_font_file_windows_hkcu_absolute_path(monkeypatch, tmp_path):
    user_fonts = tmp_path / "UserFonts"
    user_fonts.mkdir()
    font = user_fonts / "Inter-Regular.otf"
    font.write_bytes(b"user")

    def open_key(hkey, path):
        if hkey == _HKLM:
            raise OSError("no machine fonts")
        if hkey == _HKCU:
            return _FakeRegKey([("Inter (TrueType)", str(font), 1)])
        raise OSError("unexpected hive")

    _patch_winreg(monkeypatch, open_key)
    monkeypatch.setenv("SystemRoot", str(tmp_path / "Win"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert ledger._font_file_windows("Inter") == ("Inter", font)


def test_font_file_windows_scans_localappdata_when_registry_misses(monkeypatch, tmp_path):
    user_fonts = tmp_path / "Microsoft" / "Windows" / "Fonts"
    user_fonts.mkdir(parents=True)
    font = user_fonts / "Inter-Regular.ttf"
    font.write_bytes(b"scan")

    def open_key(_hkey, _path):
        raise OSError("empty registry")

    _patch_winreg(monkeypatch, open_key)
    monkeypatch.setenv("SystemRoot", str(tmp_path / "Win"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert ledger._font_file_windows("Inter") == ("Inter", font)


def test_font_file_windows_scan_prefers_regular_suffix(monkeypatch, tmp_path):
    user_fonts = tmp_path / "Microsoft" / "Windows" / "Fonts"
    user_fonts.mkdir(parents=True)
    (user_fonts / "Inter-Bold.ttf").write_bytes(b"bold")
    regular = user_fonts / "Inter.ttf"
    regular.write_bytes(b"plain")

    def open_key_missing(*_args, **_kwargs):
        raise OSError("empty registry")

    _patch_winreg(monkeypatch, open_key_missing)
    monkeypatch.setenv("SystemRoot", str(tmp_path / "Win"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert ledger._font_file_windows("Inter") == ("Inter", regular)