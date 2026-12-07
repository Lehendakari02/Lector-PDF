"""Tests for the program entry point."""

from app.main import AUTOCLOSE_FLAG, main


def test_autoclose_opens_and_quits_cleanly():
    assert main(["papiro-pdf", AUTOCLOSE_FLAG]) == 0


def test_check_signing_option(sample):
    from app.main import CHECK_SIGNING_FLAG, EXIT_SIGNING_FAILED

    start = ["papiro-pdf", CHECK_SIGNING_FLAG, str(sample("formulario.pdf"))]
    certificate = str(sample("certificado-prueba.p12"))
    assert main([*start, certificate, "prueba"]) == 0
    assert main([*start, certificate, "mala"]) == EXIT_SIGNING_FAILED
    assert main(start) == EXIT_SIGNING_FAILED


def test_the_program_starts_again_when_the_window_asked_for_it(monkeypatch):
    import app.main as program

    class WindowThatWantsToRestart(program.MainWindow):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.restart_wanted = True

    started = []
    monkeypatch.setattr(program, "MainWindow", WindowThatWantsToRestart)
    monkeypatch.setattr(program, "relaunch", lambda: started.append(True))
    assert main(["papiro-pdf", AUTOCLOSE_FLAG]) == 0
    assert started == [True]


def test_the_program_does_not_start_again_by_itself(monkeypatch):
    import app.main as program

    started = []
    monkeypatch.setattr(program, "relaunch", lambda: started.append(True))
    assert main(["papiro-pdf", AUTOCLOSE_FLAG]) == 0
    assert started == []


def test_check_print_option(sample, tmp_path):
    from app.main import CHECK_PRINT_FLAG, EXIT_PRINT_FAILED

    out = tmp_path / "impreso.pdf"
    assert main(["papiro-pdf", CHECK_PRINT_FLAG, str(sample("boe.pdf")), str(out)]) == 0
    assert out.stat().st_size > 1000
    assert main(["papiro-pdf", CHECK_PRINT_FLAG, str(sample("boe.pdf"))]) == EXIT_PRINT_FAILED
    missing = str(tmp_path / "no-existe.pdf")
    assert main(["papiro-pdf", CHECK_PRINT_FLAG, missing, str(out)]) == EXIT_PRINT_FAILED


def test_a_pdf_opened_from_the_finder_of_a_mac_reaches_the_window(qt_app, tmp_path):
    # Task 7.3: macOS sends the file as an event, not on the command line.
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QFileOpenEvent

    from app.main import _FilesFromTheSystem, _OtherCopies

    copies = _OtherCopies()
    arrived = []
    copies.files_arrived.connect(arrived.append)
    catcher = _FilesFromTheSystem(copies)
    qt_app.installEventFilter(catcher)
    try:
        pdf = str(tmp_path / "contrato.pdf")
        QCoreApplication.sendEvent(qt_app, QFileOpenEvent(pdf))
        assert arrived == []  # the window is not ready yet: it waits
        copies.window_ready()
        assert arrived == [[pdf]]
        QCoreApplication.sendEvent(qt_app, QFileOpenEvent(pdf))
        assert arrived == [[pdf], [pdf]]  # already open: straight to the window
    finally:
        qt_app.removeEventFilter(catcher)
