"""The Linux AppImage offered to the desktop, to open PDFs (task 7.6)."""

import os
import sys

import pytest

from app.core import linux_desktop

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Linux desktop folders")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "datos"))
    appdir = tmp_path / "montado"
    appdir.mkdir()
    (appdir / linux_desktop.ICON_NAME).write_bytes(b"\x89PNG icono")
    monkeypatch.setenv("APPDIR", str(appdir))
    appimage = tmp_path / "Mis programas" / "Papiro-PDF.AppImage"
    appimage.parent.mkdir()
    appimage.write_bytes(b"programa")
    appimage.chmod(0o755)
    monkeypatch.setenv("APPIMAGE", str(appimage))
    asked = []
    monkeypatch.setattr(linux_desktop, "_run", lambda *command: asked.append(command) or True)
    return appimage, asked


def test_the_entry_points_to_the_appimage_even_with_spaces(home):
    appimage, _asked = home
    text = linux_desktop.entry(appimage)
    assert f'Exec="{appimage}" %F' in text
    assert "MimeType=application/pdf;" in text
    assert f"Icon={linux_desktop.APP_ID}" in text
    odd = appimage.with_name('Papiro "PDF" $1.AppImage')
    assert 'Exec="' + str(odd.parent) + '/Papiro \\"PDF\\" \\$1.AppImage" %F' in (
        linux_desktop.entry(odd)
    )


def test_installing_writes_the_entry_and_icon_and_chooses_it_for_pdfs(home):
    appimage, asked = home
    assert linux_desktop.available() == sys.platform.startswith("linux")
    assert not linux_desktop.is_installed()
    assert linux_desktop.install()
    assert linux_desktop.is_installed()
    assert linux_desktop.desktop_file().read_text(encoding="utf-8") == linux_desktop.entry(appimage)
    assert linux_desktop.icon_file().read_bytes() == b"\x89PNG icono"
    assert ("xdg-mime", "default", linux_desktop.DESKTOP_NAME, "application/pdf") in asked
    assert linux_desktop.uninstall()
    assert not linux_desktop.is_installed()
    assert not linux_desktop.icon_file().exists()


def test_a_moved_appimage_corrects_its_entry_when_it_starts(home, tmp_path, monkeypatch):
    appimage, asked = home
    assert not linux_desktop.refresh()  # nothing installed: nothing written
    assert not linux_desktop.is_installed()
    linux_desktop.install()
    assert not linux_desktop.refresh()  # the same place: nothing to do
    moved = tmp_path / "otro sitio.AppImage"
    os.replace(appimage, moved)
    monkeypatch.setenv("APPIMAGE", str(moved))
    asked.clear()
    assert linux_desktop.refresh()
    assert f'Exec="{moved}" %F' in linux_desktop.desktop_file().read_text(encoding="utf-8")
    assert not any(command[0] == "xdg-mime" for command in asked)  # the choice is kept


def test_without_an_appimage_nothing_is_offered(home, monkeypatch):
    monkeypatch.delenv("APPIMAGE")
    assert not linux_desktop.available()
    assert not linux_desktop.install()
