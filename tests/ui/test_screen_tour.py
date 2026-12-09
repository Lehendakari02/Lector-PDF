"""Tests for the pictures of every screen (``--screen-tour``)."""

from app.ui import screen_tour


def test_every_screen_is_pictured(window, sample, wait_until, tmp_path, monkeypatch):
    monkeypatch.setattr(screen_tour, "PAUSE_MS", 10)
    window.open_document(sample("boe.pdf"))
    ended: list[int] = []
    screen_tour.take(window, tmp_path / "pantallas", ended.append)
    wait_until(lambda: ended, 60)
    assert ended == [0]
    pictures = {picture.stem for picture in (tmp_path / "pantallas").glob("*.png")}
    for wanted in ("claro-modo-1", "claro-modo-4", "oscuro-modo-4", "ajustes-1", "ayuda", "inicio"):
        assert wanted in pictures
    assert len([name for name in pictures if name.startswith("ajustes-")]) >= 7
