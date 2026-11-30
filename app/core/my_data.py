"""«Mis datos»: the personal data one writes again and again in forms.

They are kept only on this computer, in the settings of the program, and are
never sent anywhere. Each datum has a fixed key; the fields of a form are
matched to them by their names and descriptions ("DNI", "N.I.F.", "Domicilio",
"Código postal"…), the way people write them in Spanish forms.

There are profiles (task O.4): one's own data ("Yo", always there) and as many
others as wanted, of a person or of a company ("Mi empresa", "La empresa que
gestiono"). A company profile has its own data (razón social, CIF, domicilio
fiscal, IBAN) and those of whoever represents it, and its fields are matched
by how company forms call them ("Razón social", "NIF de la entidad",
"DNI del representante").
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

SETTING = "mis_datos"  # one's own data ("Yo"), as it always was
PROFILES_SETTING = "mis_datos/perfiles"  # the other profiles, in their order

PERSON = "persona"
COMPANY = "empresa"

FULL_NAME = "full_name"
SURNAMES_NAME = "surnames_name"  # "García López, Ana"
FIRST_SURNAME = "first_surname"
SECOND_SURNAME = "second_surname"
NAME = "name"
SURNAMES = "surnames"
ID = "id"
BIRTH = "birth"
ADDRESS = "address"
POSTCODE = "postcode"
TOWN = "town"
PROVINCE = "province"
PHONE = "phone"
EMAIL = "email"
IBAN = "iban"
COMPANY_NAME = "company_name"  # razón social
COMPANY_ID = "company_id"  # CIF / NIF of the company
REP_NAME = "rep_name"  # whoever represents the company
REP_ID = "rep_id"
REP_ROLE = "rep_role"  # "Administrador único", "Gerente"…

# In the order they are shown and asked for.
KEYS = (NAME, SURNAMES, ID, BIRTH, ADDRESS, POSTCODE, TOWN, PROVINCE, PHONE, EMAIL, IBAN)
COMPANY_KEYS = (
    COMPANY_NAME,
    COMPANY_ID,
    ADDRESS,
    POSTCODE,
    TOWN,
    PROVINCE,
    PHONE,
    EMAIL,
    IBAN,
    REP_NAME,
    REP_ID,
    REP_ROLE,
)


def keys_of(kind: str) -> tuple[str, ...]:
    return COMPANY_KEYS if kind == COMPANY else KEYS


# A field about someone or something else is never filled with one's data:
# "Nombre del representante", "DNI del cónyuge", "Lugar de nacimiento",
# "Tipo de documento", "Tipo de vía"…
_NOT_MINE = re.compile(
    r"\b(representante|apoderad[oa]|empresa|entidad|sociedad|razon social|padre|madre"
    r"|progenitor(a|es)?|conyuge|pareja|tutor(a|es)?|menor|hij[oa]s?|beneficiari[oa]"
    r"|testigo|cotitular|otr[oa])\b"
    r"|\b(lugar|pais|provincia|localidad|municipio|poblacion|ciudad) (de )?nacimiento\b"
    r"|\btipo\b"
)

# How forms ask for a bank account: "IBAN", "Nº de cuenta", "Cuenta bancaria",
# "Código cuenta cliente (CCC)", "Domiciliación bancaria".
_IBAN_WORDS = (
    r"\biban\b|\bccc\b|\bc c c\b|\bcodigo (de )?cuenta\b|\bcuenta (bancaria|corriente)\b"
    r"|\b(numero|n|no|num) (de )?cuenta\b|\bcuenta\b|\bdomiciliacion\b"
)

# What a field is called, as words (no accents, lower case) -> the datum.
# The first rule that matches wins, so the longer ones go first. The words
# that only say whose it is ("del solicitante", "del interesado") come last:
# "DNI del solicitante" asks for the DNI.
_RULES: tuple[tuple[str, str], ...] = (
    (r"\bnombre (y|e) apellidos?\b", FULL_NAME),
    (r"\bapellidos? (y|,)? ?nombre\b", SURNAMES_NAME),
    (r"\bnombre completo\b", FULL_NAME),
    # "Nombre del solicitante" alone asks for the whole name.
    (r"\bnombre (del?|de la) (solicitante|interesad[oa]|firmante|titular|declarante)\b", FULL_NAME),
    (r"\bcorreo\b|\be ?mail\b|\bemail\b", EMAIL),
    (r"\btitular(es)? (de )?(la )?cuenta\b", FULL_NAME),
    (_IBAN_WORDS, IBAN),
    (r"\bcodigo postal\b|\bcod postal\b|\bc ?p\b", POSTCODE),
    (r"\bfecha( de)? nacimiento\b|\bnacimiento\b", BIRTH),
    (r"\b(primer|1 ?e?r?) apellido\b|\bapellido (1|primero)\b", FIRST_SURNAME),
    (r"\bsegundo apellido\b|\b2 ?o? apellido\b|\bapellido (2|segundo)\b", SECOND_SURNAME),
    (r"\bapellidos?\b", SURNAMES),
    (r"\bnombre de la (via|calle)\b", ADDRESS),
    (r"\bnombre\b", NAME),
    (r"\b(dni|nif|nie|n i f|d n i|n i e)\b|\bdocumento( de)? identidad\b", ID),
    (r"\b(numero )?(de )?documento\b|\bidentificacion\b", ID),
    (r"\bdireccion\b|\bdomicilio\b|\bcalle\b|\bvia\b", ADDRESS),
    (r"\blocalidad\b|\bmunicipio\b|\bpoblacion\b|\bciudad\b", TOWN),
    (r"\bprovincia\b", PROVINCE),
    (r"\btelefono\b|\bmovil\b|\btlf\b|\btfno\b|\btel\b", PHONE),
    (r"\b(solicitante|interesad[oa]|firmante|titular|declarante)\b", FULL_NAME),
)

# The little words that belong to the surname after them ("de la Fuente").
_PARTICLES = {"de", "del", "la", "las", "los", "y", "san", "santa", "da", "das", "dos"}


def split_surnames(surnames: str) -> tuple[str, str]:
    """The first and the second surname: "de la Fuente García" is
    ("de la Fuente", "García")."""
    words = surnames.split()
    first: list[str] = []
    while words:
        word = words.pop(0)
        first.append(word)
        if word.lower() not in _PARTICLES:
            break
    return " ".join(first), " ".join(words)


def plain_words(text: str) -> str:
    """Lower case, no accents (the ñ is kept), only letters and numbers."""
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(
        char
        for index, char in enumerate(text)
        # The tilde of the ñ stays; any other accent goes.
        if unicodedata.category(char) != "Mn"
        or (char == "̃" and index > 0 and text[index - 1] == "n")
    )
    text = unicodedata.normalize("NFC", text)
    # Split joined names: "codigoPostal" -> "codigo postal".
    text = re.sub(r"[^0-9a-zñ]+", " ", text)
    return " ".join(text.split())


def _camel_split(text: str) -> str:
    return re.sub(r"(?<=[a-záéíóúñ])(?=[A-ZÁÉÍÓÚÑ])", " ", text)


# For a company profile. Fields about the representative ("Nombre del
# representante", "DNI del apoderado") get his or her data; fields about other
# people ("DNI del cónyuge", "Nombre del padre") nothing; the bank is not the
# company ("Entidad bancaria"). The person's own words ("Nombre", "Apellidos",
# "DNI", "Fecha de nacimiento") are not the company's: they are left alone.
_REPRESENTATIVE = re.compile(r"\b(representante|apoderad[oa]|administrador(a)?)\b")
_NOT_THE_COMPANY = re.compile(
    r"\b(padre|madre|progenitor(a|es)?|conyuge|pareja|tutor(a|es)?|menor|hij[oa]s?"
    r"|beneficiari[oa]|testigo|cotitular|otr[oa]|trabajador(a|es)?|emplead[oa]s?)\b"
    r"|\bentidad (bancaria|financiera|de credito)\b|\bbanco\b|\bsucursal\b|\btipo\b"
    r"|\bnacimiento\b"
)
_ID_WORDS = r"\b(dni|nif|nie|n i f|d n i|n i e|cif|c i f)\b|\bdocumento\b|\bidentificacion\b"
_REP_RULES: tuple[tuple[str, str], ...] = (
    (_ID_WORDS, REP_ID),
    (r"\bcargo\b|\ben calidad de\b", REP_ROLE),
    (r"\bnombre\b|\bapellidos?\b", REP_NAME),
)
_COMPANY_RULES: tuple[tuple[str, str], ...] = (
    (r"\bcorreo\b|\be ?mail\b|\bemail\b", EMAIL),
    (r"\btitular(es)? (de )?(la )?cuenta\b", COMPANY_NAME),
    (_IBAN_WORDS, IBAN),
    (r"\brazon social\b|\bdenominacion\b|\bnombre comercial\b", COMPANY_NAME),
    (r"\b(nombre|datos) (de )?(la )?(empresa|entidad|sociedad|mercantil)\b", COMPANY_NAME),
    (r"\b(cif|c i f|nif|n i f)\b", COMPANY_ID),
    (r"\bcodigo postal\b|\bcod postal\b|\bc ?p\b", POSTCODE),
    (r"\bnombre de la (via|calle)\b", ADDRESS),
    (r"\bdireccion\b|\bdomicilio\b|\bcalle\b|\bvia\b|\bsede\b", ADDRESS),
    (r"\blocalidad\b|\bmunicipio\b|\bpoblacion\b|\bciudad\b", TOWN),
    (r"\bprovincia\b", PROVINCE),
    (r"\btelefono\b|\bmovil\b|\btlf\b|\btfno\b|\btel\b", PHONE),
    (r"\b(empresa|entidad|sociedad|mercantil)\b", COMPANY_NAME),
    (r"\bcargo\b", REP_ROLE),
)


def _company_datum(words: str) -> str | None:
    if _NOT_THE_COMPANY.search(words):
        return None
    if _REPRESENTATIVE.search(words):
        for pattern, key in _REP_RULES:
            if re.search(pattern, words):
                return key
        # "Representante" alone asks for the name; "Domicilio del
        # representante" for something not kept.
        return (
            REP_NAME
            if len(words.split()) <= 3
            and not re.search(r"\b(domicilio|direccion|telefono|correo|email|firma|fecha)\b", words)
            else None
        )
    for pattern, key in _COMPANY_RULES:
        if re.search(pattern, words):
            return key
    return None


def datum_for(*names: str, kind: str = PERSON) -> str | None:
    """The datum a field asks for, by what it is called (its description
    first, then its name), or None. ``kind`` is that of the profile."""
    for name in names:
        words = plain_words(_camel_split(name or ""))
        if not words:
            continue
        if kind == COMPANY:
            return _company_datum(words)
        if _NOT_MINE.search(words):
            return None
        for pattern, key in _RULES:
            if re.search(pattern, words):
                return key
    return None


@dataclass(frozen=True)
class MyData:
    """The data of one profile: key -> value ("" if not given). ``title`` is
    what the profile is called ("" for one's own, "Yo")."""

    values: dict
    kind: str = PERSON
    title: str = ""

    @classmethod
    def from_setting(cls, stored, kind: str = PERSON, title: str = "") -> MyData:
        kind = COMPANY if kind == COMPANY else PERSON
        values = {}
        for key in keys_of(kind):
            value = stored.get(key, "") if isinstance(stored, dict) else ""
            values[key] = value.strip() if isinstance(value, str) else ""
        return cls(values, kind, title.strip() if isinstance(title, str) else "")

    @property
    def keys(self) -> tuple[str, ...]:
        return keys_of(self.kind)

    def to_setting(self) -> dict:
        return {key: self.values[key] for key in self.keys if self.values.get(key)}

    @property
    def empty(self) -> bool:
        return not any(self.values.get(key) for key in self.keys)

    def value(self, key: str) -> str:
        if self.kind == COMPANY:
            return self.values.get(key, "")
        name, surnames = self.values.get(NAME, ""), self.values.get(SURNAMES, "")
        if key == FULL_NAME:
            return " ".join(part for part in (name, surnames) if part)
        if key == SURNAMES_NAME:
            return ", ".join(part for part in (surnames, name) if part)
        if key == FIRST_SURNAME:
            return split_surnames(surnames)[0]
        if key == SECOND_SURNAME:
            return split_surnames(surnames)[1]
        return self.values.get(key, "")

    def filled(self) -> list[tuple[str, str]]:
        """(key, value) of the data given, in their order."""
        return [(key, self.values[key]) for key in self.keys if self.values.get(key)]

    def datum_for(self, *names: str) -> str | None:
        """The datum of this profile a field asks for, or None."""
        return datum_for(*names, kind=self.kind)


@dataclass(frozen=True)
class Profiles:
    """One's own data ("Yo", first and always there) and the other profiles."""

    profiles: tuple[MyData, ...]

    @classmethod
    def from_settings(cls, mine, others) -> Profiles:
        found = [MyData.from_setting(mine)]
        for stored in others if isinstance(others, list) else ():
            if not isinstance(stored, dict):
                continue
            title = stored.get("nombre", "")
            if not isinstance(title, str) or not title.strip():
                continue
            found.append(MyData.from_setting(stored.get("datos"), stored.get("tipo"), title))
        return cls(tuple(found))

    def to_settings(self) -> tuple[dict, list]:
        """What goes in SETTING (one's own data) and in PROFILES_SETTING."""
        mine, *others = self.profiles
        return mine.to_setting(), [
            {"nombre": profile.title, "tipo": profile.kind, "datos": profile.to_setting()}
            for profile in others
        ]

    @property
    def mine(self) -> MyData:
        return self.profiles[0]

    @property
    def filled(self) -> tuple[MyData, ...]:
        """The profiles with some datum, in their order."""
        return tuple(profile for profile in self.profiles if not profile.empty)

    @property
    def empty(self) -> bool:
        return not self.filled


# ---- checking what is written ------------------------------------------------------

_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
_CIF_LETTERS = "JABCDEFGHI"


def _compact(text: str) -> str:
    return re.sub(r"[\s.\-/]", "", text).upper()


def id_looks_wrong(text: str) -> bool:
    """A DNI, NIE or CIF whose control letter or digit does not add up. Other
    things (a passport, a foreign number) are not judged."""
    code = _compact(text)
    if re.fullmatch(r"\d{8}[A-Z]", code):
        return _DNI_LETTERS[int(code[:8]) % 23] != code[8]
    if re.fullmatch(r"[XYZ]\d{7}[A-Z]", code):
        number = int(str("XYZ".index(code[0])) + code[1:8])
        return _DNI_LETTERS[number % 23] != code[8]
    if re.fullmatch(r"[ABCDEFGHJNPQRSUVW]\d{7}[0-9A-J]", code):
        digits = [int(char) for char in code[1:8]]
        total = sum(digits[1::2])
        for digit in digits[0::2]:
            total += sum(divmod(digit * 2, 10))
        control = (10 - total % 10) % 10
        return code[8] not in (str(control), _CIF_LETTERS[control])
    if re.fullmatch(r"[KLM]\d{7}[A-Z]", code):
        return _DNI_LETTERS[int(code[1:8]) % 23] != code[8]
    return False


_IBAN_LENGTHS = {"ES": 24, "AD": 24, "PT": 25, "FR": 27, "DE": 22, "IT": 27, "GB": 22}


def iban_looks_wrong(text: str) -> bool:
    """An IBAN whose check digits do not add up (a mistyped number)."""
    code = _compact(text)
    if not re.fullmatch(r"[A-Z]{2}\d{2}[0-9A-Z]{8,30}", code):
        return bool(code) and code[:2].isalpha()
    if len(code) != _IBAN_LENGTHS.get(code[:2], len(code)):
        return True
    turned = code[4:] + code[:4]
    number = "".join(str(int(char, 36)) for char in turned)
    return int(number) % 97 != 1


def choice_for(value: str, choices: tuple[str, ...]) -> str | None:
    """The choice of a list that is ``value`` ("bizkaia" is "Bizkaia")."""
    wanted = plain_words(value)
    for choice in choices:
        if plain_words(choice) == wanted:
            return choice
    return None
