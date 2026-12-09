"""Hidden option of the automatic builds: ``--screen-tour FOLDER PDF``.

The program takes a picture of each of its screens (every mode, every tab of
Ajustes, the help, «Acerca de», the start screen), light and dark, and quits. It is how the
versions nobody can try by hand (Mac, Linux) are looked at screen by screen on
GitHub. The pictures are taken by the program itself: on GitHub's Mac no other
program may press keys or capture the screen.
"""

from __future__ import annotations

import traceback
from collections.abc import Callable, Iterator
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget

from app.ui.features import MODES
from app.ui.theme import Theme

FLAG = "--screen-tour"
EXIT_FAILED = 13
PAUSE_MS = 700  # for each screen to be drawn


def save(widget: QWidget, folder: Path, name: str) -> None:
    widget.grab().save(str(folder / f"{name}.png"))
    print(f"Screen: {name}", flush=True)


def _screens(window, folder: Path) -> Iterator[int]:
    """Each step shows a screen and says how long to wait before the next."""
    for theme_name, theme in (("claro", Theme.LIGHT), ("oscuro", Theme.DARK)):
        window.set_theme(theme, remember=False)
        for number, mode in enumerate(MODES, start=1):
            window.set_mode(mode)
            yield PAUSE_MS
            save(window, folder, f"{theme_name}-modo-{number}")
        if theme is Theme.DARK:
            break  # the windows below only once, in light
        dialog = window.open_settings()
        for index in range(dialog.tabs.count()):
            dialog.tabs.setCurrentIndex(index)
            yield PAUSE_MS
            save(dialog, folder, f"ajustes-{index + 1}")
            bar = dialog.tabs.widget(index).verticalScrollBar()
            if bar.maximum() > 0:  # what is further down, too
                bar.setValue(bar.maximum())
                yield PAUSE_MS
                save(dialog, folder, f"ajustes-{index + 1}-abajo")
        dialog.close()
        window.open_help()
        yield PAUSE_MS * 2
        save(window.help_window, folder, "ayuda")
        window.help_window.close()
        about = window.show_about()
        yield PAUSE_MS
        save(about, folder, "acerca-de")
        about.close()
    # Last, the start screen (no document open), with its keys.
    window.set_theme(Theme.LIGHT, remember=False)
    window.set_mode(MODES[0])
    while window.document_tabs.count():
        window.close_document(0, ask=False)
    yield PAUSE_MS
    save(window, folder, "inicio")
    window.set_theme(Theme.SYSTEM, remember=False)


def take(window, folder: Path, done: Callable[[int], None]) -> None:
    """Go through the screens, then ``done(exit code)``."""
    folder.mkdir(parents=True, exist_ok=True)
    steps = _screens(window, folder)

    def next_step() -> None:
        try:
            wait = next(steps)
        except StopIteration:
            done(0)
            return
        except Exception:  # noqa: BLE001 (any failure ends the check, explained)
            traceback.print_exc()
            done(EXIT_FAILED)
            return
        QTimer.singleShot(wait, next_step)

    next_step()
