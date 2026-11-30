"""The menu of a tab (right click) and opening again a tab closed by mistake."""

from PySide6.QtWidgets import QApplication

from app.ui import main_window as main_window_module


def open_samples(window, sample, *names):
    window.show_problem_dialogs = False
    for name in names:
        assert window.open_document(sample(name))


def tab_names(window) -> list[str]:
    return [page.path.name for page in window.documents]


def menu_texts(window, index: int) -> dict[str, object]:
    menu = window.tab_menu(index)
    return {action.text(): action for action in menu.actions() if action.text()}


def test_ctrl_shift_t_opens_the_last_closed_tab_again(window, sample):
    open_samples(window, sample, "boe.pdf", "largo.pdf", "formulario.pdf")
    window.close_document(1)
    window.close_document()  # formulario.pdf, in front
    assert tab_names(window) == ["boe.pdf"]
    assert window.reopen_tab_action.shortcut().toString() == "Ctrl+Shift+T"
    window.reopen_tab_action.trigger()
    assert tab_names(window) == ["boe.pdf", "formulario.pdf"]
    window.reopen_tab_action.trigger()
    assert tab_names(window) == ["boe.pdf", "formulario.pdf", "largo.pdf"]
    assert not window.reopen_closed_tab(), "nothing left to open again"


def test_a_closed_file_that_is_gone_is_skipped(window, sample, tmp_path):
    copy = tmp_path / "copia.pdf"
    copy.write_bytes(sample("boe.pdf").read_bytes())
    open_samples(window, sample, "largo.pdf")
    assert window.open_document(copy)
    window.close_document()
    window.close_document()
    copy.unlink()
    assert window.reopen_closed_tab()
    assert tab_names(window) == ["largo.pdf"]


def test_the_tab_menu_closes_the_others_and_those_on_the_right(window, sample):
    open_samples(window, sample, "boe.pdf", "largo.pdf", "formulario.pdf")
    texts = menu_texts(window, 1)
    for wanted in (
        "Ver al lado",
        "Cerrar",
        "Cerrar las demás",
        "Cerrar las de la derecha",
        "Abrir la carpeta",
        "Copiar la ruta del archivo",
    ):
        assert wanted in texts, wanted
    texts["Cerrar las de la derecha"].trigger()
    assert tab_names(window) == ["boe.pdf", "largo.pdf"]
    menu_texts(window, 0)["Cerrar las demás"].trigger()
    assert tab_names(window) == ["boe.pdf"]


def test_a_single_tab_has_its_menu_too(window, sample):
    open_samples(window, sample, "boe.pdf")
    texts = menu_texts(window, 0)
    assert "Ver al lado" not in texts
    assert not texts["Cerrar las demás"].isEnabled()
    texts["Copiar la ruta del archivo"].trigger()
    assert QApplication.clipboard().text() == str(window.documents[0].path)


def test_closing_others_with_changes_asks_once(window, sample, monkeypatch):
    open_samples(window, sample, "boe.pdf", "largo.pdf", "formulario.pdf")
    asked = []
    for page in window.documents[1:]:
        page.view._saved_depth = page.view._depth - 1  # as if something were changed

    def answer(pages):
        asked.append(len(pages))
        return main_window_module.CANCEL

    monkeypatch.setattr(window, "_ask_unsaved", answer)
    window.close_documents(window.documents[1:])
    assert asked == [2]
    assert len(window.documents) == 3, "Cancelar closes nothing"
