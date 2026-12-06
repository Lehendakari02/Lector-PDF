"""Tests for the pieces of «Enviar por correo» that do not need Windows."""

import os
import sys
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from app.core import mail
from app.core.settings import Settings


def test_the_subject_is_the_name_of_the_document(tmp_path):
    assert mail.subject_for(tmp_path / "Contrato de alquiler.pdf") == "Contrato de alquiler"


@pytest.mark.parametrize("service", mail.WEB_CHOICES)
def test_every_web_mail_gets_the_subject_with_accents_and_signs(service):
    subject = "Solicitud año 2026 & más"
    address = mail.compose_url(service, subject)
    parts = urlsplit(address)
    if service == mail.OTHER:
        assert parts.scheme == "mailto"
    else:
        assert parts.scheme == "https"
    found = parse_qs(parts.query)
    key = "su" if service == mail.GMAIL else "subject"
    assert found[key] == [subject]


def test_the_choice_is_only_a_known_one(tmp_path):
    settings = Settings(tmp_path / "ajustes.json")
    assert mail.choice(settings) is None
    settings.set(mail.SETTING, "paloma mensajera")
    assert mail.choice(settings) is None
    settings.set(mail.SETTING, mail.GMAIL)
    assert mail.choice(settings) == mail.GMAIL
    assert mail.lighter_wanted(settings)
    settings.set(mail.LIGHTER_SETTING, False)
    assert not mail.lighter_wanted(settings)


def test_a_copy_keeps_the_name_of_the_document(tmp_path):
    first = mail.copy_target(tmp_path, "Factura.pdf")
    second = mail.copy_target(tmp_path, "Factura.pdf")
    assert first.name == second.name == "Factura.pdf"
    assert first != second and first.parent.is_dir()


def test_old_copies_go_and_recent_ones_stay(tmp_path):
    old = mail.copy_target(tmp_path, "viejo.pdf")
    old.write_bytes(b"%PDF")
    recent = mail.copy_target(tmp_path, "nuevo.pdf")
    recent.write_bytes(b"%PDF")
    week_ago = time.time() - 8 * 86400
    os.utime(old.parent, (week_ago, week_ago))
    assert mail.tidy(tmp_path) == 1
    assert not old.exists() and recent.exists()
    assert mail.tidy(tmp_path / "no existe") == 0


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has Simple MAPI")
def test_without_windows_there_is_no_mail_program(tmp_path):
    assert mail.default_program() is None
    with pytest.raises(mail.MailError):
        mail.send_with_program(tmp_path / "a.pdf", "a")


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has a registry")
def test_reading_the_mail_program_of_windows_never_fails():
    name = mail.default_program()
    assert name is None or (isinstance(name, str) and name)
