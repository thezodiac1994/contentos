"""Font ledger lookup: Windows registry path vs fontconfig on Linux."""
import sys
from pathlib import Path

import pytest

from contentos.pipeline import ledger
from contentos.pipeline.machine import ProvenanceError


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