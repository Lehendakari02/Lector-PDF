"""The warning over a form that only Adobe Reader fills (XFA)."""

import shutil
from pathlib import Path

import pytest

from app.core.xfa import XfaKind


@pytest.fixture
def opened(window, sample, tmp_path, wait_until):
    window.show_problem_dialogs = False

    def open_it(name):
        path = tmp_path / name
        shutil.copy(sample(name), path)
        assert window.open_document(path)
        wait_until(lambda: window.pdf_view.page_count)
        return path

    return open_it


@pytest.fixture
def adobe(window, monkeypatch, tmp_path):
    """Adobe Reader is on this computer; what it is asked to open is kept."""
    program = tmp_path / "Acrobat.exe"
    started: list[tuple[Path, list[str]]] = []
    monkeypatch.setattr(window, "adobe_reader", lambda: program)
    monkeypatch.setattr(
        window, "start_program", lambda exe, args: started.append((exe, args)) or True
    )
    return program, started


@pytest.fixture
def no_adobe(window, monkeypatch):
    monkeypatch.setattr(window, "adobe_reader", lambda: None)
    started = []
    monkeypatch.setattr(window, "start_program", lambda *args: started.append(args) or True)
    return started


def test_a_dynamic_form_says_at_once_that_only_adobe_fills_it(window, opened, adobe):
    program, started = adobe
    path = opened("formulario-xfa-dinamico.pdf")
    banner = window.current_document.xfa_banner
    assert banner.isVisibleTo(window)
    assert banner.kind is XfaKind.DYNAMIC
    assert "solo se puede rellenar en Adobe Reader" in banner.message.text()
    assert "Please wait" in banner.message.text()
    assert banner.adobe_button.isVisibleTo(window)
    banner.adobe_button.click()
    assert started == [(program, [str(path)])]
    assert "Adobe Reader" in window.statusBar().currentMessage()


def test_a_hybrid_form_can_be_filled_here_but_warns(window, opened, adobe, wait_until):
    opened("formulario-xfa-hibrido.pdf")
    banner = window.current_document.xfa_banner
    assert banner.isVisibleTo(window)
    assert banner.kind is XfaKind.HYBRID
    assert "Puedes rellenarlo aquí" in banner.message.text()
    wait_until(lambda: window.pdf_view.fields_of(0))
    assert window.fill_form()  # its ordinary fields work


def test_without_adobe_it_says_it_is_free_and_offers_help(window, opened, no_adobe):
    opened("formulario-xfa-dinamico.pdf")
    banner = window.current_document.xfa_banner
    assert not banner.adobe_button.isVisibleTo(window)
    assert "gratuito" in banner.message.text()
    banner.help_button.click()
    assert window.help_window.isVisible()
    assert window.help_window.current.id == "xfa_forms"
    assert not window.open_in_adobe()  # nothing to start: the help page instead
    assert no_adobe == []


def test_entendido_hides_it(window, opened, no_adobe):
    opened("formulario-xfa-dinamico.pdf")
    banner = window.current_document.xfa_banner
    banner.close_button.click()
    assert not banner.isVisibleTo(window)


def test_ordinary_forms_get_no_warning(window, opened, no_adobe):
    opened("formulario.pdf")
    assert not window.current_document.xfa_banner.isVisibleTo(window)
    assert window.current_document.xfa is None


def test_each_tab_has_its_own_warning(window, opened, no_adobe):
    opened("formulario-xfa-dinamico.pdf")
    first = window.current_document
    opened("boe.pdf")
    assert not window.current_document.xfa_banner.isVisibleTo(window)
    assert first.xfa_banner.isVisibleTo(first)


def test_filling_a_dynamic_form_explains_why_not(window, opened, no_adobe):
    opened("formulario-xfa-dinamico.pdf")
    banner = window.current_document.xfa_banner
    banner.close_button.click()
    assert not window.fill_form()
    assert "Adobe Reader" in window.statusBar().currentMessage()
    assert banner.isVisibleTo(window)  # the warning comes back to say it


def test_mis_datos_does_not_write_over_a_please_wait_page(window, opened, no_adobe):
    opened("formulario-xfa-dinamico.pdf")
    assert window.show_my_data() is None
    assert "Adobe Reader" in window.statusBar().currentMessage()


def test_opening_in_adobe_with_unsaved_changes_says_they_do_not_go(
    window, opened, adobe, monkeypatch
):
    opened("formulario-xfa-hibrido.pdf")
    monkeypatch.setattr(type(window.pdf_view), "modified", property(lambda _self: True))
    assert window.open_in_adobe()
    assert "no has guardado" in window.statusBar().currentMessage()


def test_when_adobe_does_not_start_it_says_so(window, opened, monkeypatch, tmp_path):
    monkeypatch.setattr(window, "adobe_reader", lambda: tmp_path / "Acrobat.exe")
    monkeypatch.setattr(window, "start_program", lambda *_args: False)
    opened("formulario-xfa-dinamico.pdf")
    assert not window.open_in_adobe()
    assert "No se ha podido abrir" in window.statusBar().currentMessage()
