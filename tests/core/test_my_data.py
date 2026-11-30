"""Tests for «Mis datos»: kept data and which field asks for which."""

import pymupdf

from app.core.commands import command_from_dict
from app.core.forms import TEXT, FillField, FillFields, page_fields
from app.core.my_data import (
    ADDRESS,
    BIRTH,
    EMAIL,
    FIRST_SURNAME,
    FULL_NAME,
    ID,
    NAME,
    PHONE,
    POSTCODE,
    PROVINCE,
    SECOND_SURNAME,
    SURNAMES,
    SURNAMES_NAME,
    TOWN,
    MyData,
    choice_for,
    datum_for,
)


def test_fields_are_matched_as_spanish_forms_call_them():
    cases = {
        "Nombre y apellidos": FULL_NAME,
        "APELLIDOS, NOMBRE": SURNAMES_NAME,
        "Nombre del solicitante": FULL_NAME,
        "nombre": NAME,
        "Primer apellido": FIRST_SURNAME,
        "Apellidos": SURNAMES,
        "D.N.I.": ID,
        "N.I.F./N.I.E.": ID,
        "Número de documento": ID,
        "Domicilio": ADDRESS,
        "Dirección": ADDRESS,
        "codigoPostal": POSTCODE,
        "C.P.": POSTCODE,
        "Municipio": TOWN,
        "Provincia": PROVINCE,
        "Teléfono móvil": PHONE,
        "Correo electrónico": EMAIL,
        "e-mail": EMAIL,
        "Fecha de nacimiento": BIRTH,
    }
    for name, key in cases.items():
        assert datum_for(name) == key, name
    assert datum_for("Observaciones") is None
    assert datum_for("", "dni") == ID, "the name, when there is no description"


def test_fields_about_someone_else_or_another_thing_are_not_mine():
    # Review of Phase 3, A2: these got one's name or the date of birth.
    cases = {
        "DNI del solicitante": ID,
        "NIF del interesado": ID,
        "Domicilio del interesado": ADDRESS,
        "Correo electrónico del solicitante": EMAIL,
        "Teléfono del titular": PHONE,
        "Primer apellido": FIRST_SURNAME,
        "Segundo apellido": SECOND_SURNAME,
        "2º apellido": SECOND_SURNAME,
        "Apellido 1": FIRST_SURNAME,
        "Nombre de la vía": ADDRESS,
        "Solicitante": FULL_NAME,
        "Lugar de nacimiento": None,
        "Provincia de nacimiento": None,
        "País de nacimiento": None,
        "Tipo de documento": None,
        "Tipo de vía": None,
        "Nombre del representante": None,
        "DNI del cónyuge": None,
        "Nombre de la empresa": None,
        "Apellidos del padre": None,
    }
    for name, key in cases.items():
        assert datum_for(name) == key, name


def test_the_surnames_are_split_and_put_in_the_order_asked():
    data = MyData.from_setting({NAME: "Ana", SURNAMES: "de la Fuente García"})
    assert data.value(FIRST_SURNAME) == "de la Fuente"
    assert data.value(SECOND_SURNAME) == "García"
    assert data.value(SURNAMES_NAME) == "de la Fuente García, Ana"
    single = MyData.from_setting({NAME: "Ane", SURNAMES: "Etxeberria"})
    assert (single.value(FIRST_SURNAME), single.value(SECOND_SURNAME)) == ("Etxeberria", "")


def test_the_data_are_kept_and_the_full_name_is_made():
    data = MyData.from_setting({NAME: " Íñigo ", SURNAMES: "Pérez Muñoz", "otro": "x"})
    assert data.value(FULL_NAME) == "Íñigo Pérez Muñoz"
    assert data.to_setting() == {NAME: "Íñigo", SURNAMES: "Pérez Muñoz"}
    assert MyData.from_setting(None).empty
    assert choice_for("bizkaia", ("Álava", "Bizkaia")) == "Bizkaia"
    assert choice_for("Alava", ("Álava", "Bizkaia")) == "Álava"
    assert choice_for("Navarra", ("Álava",)) is None


def test_several_fields_are_one_change(full_form):
    with pymupdf.open(full_form) as doc:
        order = FillFields(
            (FillField(0, "nombre", TEXT, "", "Íñigo"), FillField(0, "dni", TEXT, "", "1234Z"))
        )
        assert command_from_dict(order.to_dict()) == order
        order.apply(doc)
        values = {field.name: field.value for field in page_fields(doc, 0)}
        assert (values["nombre"], values["dni"]) == ("Íñigo", "1234Z")
        order.undo(doc)
        values = {field.name: field.value for field in page_fields(doc, 0)}
        assert (values["nombre"], values["dni"]) == ("", "")


# ---- company data and profiles (O.4) --------------------------------------------


def test_company_fields_are_matched_as_company_forms_call_them():
    from app.core.my_data import (
        COMPANY,
        COMPANY_ID,
        COMPANY_NAME,
        IBAN,
        REP_ID,
        REP_NAME,
        REP_ROLE,
    )

    cases = {
        "Razón social": COMPANY_NAME,
        "Nombre o razón social": COMPANY_NAME,
        "Denominación social": COMPANY_NAME,
        "Nombre de la empresa": COMPANY_NAME,
        "Entidad": COMPANY_NAME,
        "CIF": COMPANY_ID,
        "N.I.F. de la entidad": COMPANY_ID,
        "nifEmpresa": COMPANY_ID,
        "Domicilio fiscal": ADDRESS,
        "Domicilio social": ADDRESS,
        "Código postal": POSTCODE,
        "Municipio": TOWN,
        "Provincia": PROVINCE,
        "Teléfono": PHONE,
        "Correo electrónico": EMAIL,
        "IBAN": IBAN,
        "Nº de cuenta": IBAN,
        "Código cuenta cliente (CCC)": IBAN,
        "Titular de la cuenta": COMPANY_NAME,
        "Nombre del representante": REP_NAME,
        "Apellidos y nombre del representante legal": REP_NAME,
        "Representante": REP_NAME,
        "DNI del representante": REP_ID,
        "NIF del apoderado": REP_ID,
        "Cargo": REP_ROLE,
        "Cargo del representante": REP_ROLE,
        # Not the company's, or not kept: left alone.
        "Entidad bancaria": None,
        "Domicilio del representante": None,
        "DNI del trabajador": None,
        "Nombre del padre": None,
        "Fecha de nacimiento": None,
        "Nombre": None,
        "Apellidos": None,
        "DNI": None,
        "Tipo de vía": None,
        "Observaciones": None,
    }
    for name, key in cases.items():
        assert datum_for(name, kind=COMPANY) == key, name


def test_one_s_own_bank_account_is_kept_too():
    from app.core.my_data import IBAN

    assert datum_for("IBAN") == IBAN
    assert datum_for("Número de cuenta") == IBAN
    assert datum_for("Titular de la cuenta") == FULL_NAME, "not the number"
    assert datum_for("Entidad bancaria") is None
    assert datum_for("Correo electrónico") == EMAIL, "a mail is no account"


def test_profiles_are_kept_in_their_order_and_the_old_data_stay_one_s_own():
    from app.core.my_data import COMPANY, COMPANY_ID, COMPANY_NAME, IBAN, PERSON, Profiles

    # What was saved before profiles existed is still "Yo".
    old = Profiles.from_settings({NAME: "Ane", ID: "12345678Z"}, None)
    assert len(old.profiles) == 1 and old.mine.value(NAME) == "Ane"
    stored = [
        {
            "nombre": "Mi empresa",
            "tipo": COMPANY,
            "datos": {COMPANY_NAME: "Txalupa S.L.", COMPANY_ID: "B12345674"},
        },
        {"nombre": "Ama", "tipo": PERSON, "datos": {NAME: "Miren"}},
        {"nombre": "", "tipo": COMPANY, "datos": {}},  # no name: dropped
        "rubbish",
        {"nombre": "Vacía", "tipo": "otra cosa", "datos": None},  # a person, empty
    ]
    profiles = Profiles.from_settings({NAME: "Ane"}, stored)
    assert [p.title for p in profiles.profiles] == ["", "Mi empresa", "Ama", "Vacía"]
    company = profiles.profiles[1]
    assert company.kind == COMPANY and company.value(COMPANY_NAME) == "Txalupa S.L."
    assert company.datum_for("Razón social") == COMPANY_NAME
    assert company.value(FULL_NAME) == "", "a company has no full name of a person"
    assert [p.title for p in profiles.filled] == ["", "Mi empresa", "Ama"]
    mine, others = profiles.to_settings()
    assert mine == {NAME: "Ane"}
    assert others[0] == {
        "nombre": "Mi empresa",
        "tipo": COMPANY,
        "datos": {COMPANY_NAME: "Txalupa S.L.", COMPANY_ID: "B12345674"},
    }
    again = Profiles.from_settings(mine, others)
    assert again == profiles
    assert IBAN in company.keys and NAME not in company.keys


def test_wrong_numbers_are_noticed_and_others_not_judged():
    from app.core.my_data import iban_looks_wrong, id_looks_wrong

    for good in ("12345678Z", "12.345.678-z", "X1234567L", "B12345674", "Q2826000H", ""):
        assert not id_looks_wrong(good), good
    for bad in ("12345678A", "X1234567A", "B12345678"):
        assert id_looks_wrong(bad), bad
    assert not id_looks_wrong("PAA123456"), "a passport is not judged"
    assert not iban_looks_wrong("ES91 2100 0418 4502 0005 1332")
    assert not iban_looks_wrong("")
    assert iban_looks_wrong("ES91 2100 0418 4502 0005 1333"), "one figure changed"
    assert iban_looks_wrong("ES91 2100 0418"), "too short"
    assert not iban_looks_wrong("2100 0418 4502 0005 1332"), "an old CCC is not judged"
