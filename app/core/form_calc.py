"""Calculations and formats of PDF forms, without running their scripts.

A form PDF made with Adobe Acrobat keeps small JavaScript programs in its
fields: one works out a total ("calculate"), another shows an amount as
money or a date as a date ("format"). This program never runs a script of a
PDF (it would be a door open to whatever the file wants to do). Instead it
recognises the few standard ones that Acrobat writes itself when the form is
made, and does what they say:

- *Calculate*: ``AFSimple_Calculate`` (the sum, product, average, minimum or
  maximum of some fields: Acrobat's «El valor es la suma (+) de los campos…»)
  and Acrobat's *simplified field notation* («precio * cantidad»), which
  Acrobat keeps between ``BVCALC`` and ``EVCALC``.
- *Format*: ``AFNumber_Format`` (amounts, with thousands, decimals and
  currency), ``AFPercent_Format`` and ``AFDate_FormatEx`` / ``AFDate_Format``.

Any other script is left alone: its field is filled as a plain field.

As in Acrobat, a field keeps its *value* plainly (``1234.5``) and *shows* it
formatted (``1.234,50 €``, drawn in how it looks). A date keeps the date as
shown. The fields that are worked out are listed in the order of
``/AcroForm/CO``, which is the order Acrobat follows.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# ---- formats -------------------------------------------------------------------

# How AFNumber_Format writes a number ("sepStyle"): (thousands, decimals).
_SEPARATORS = {0: (",", "."), 1: ("", "."), 2: (".", ","), 3: ("", ","), 4: ("'", ".")}


@dataclass(frozen=True)
class NumberFormat:
    """An amount (``AFNumber_Format``) or a percentage (``AFPercent_Format``)."""

    decimals: int = 2
    separators: int = 0  # Acrobat's sepStyle (see _SEPARATORS)
    negative: int = 0  # Acrobat's negStyle: 0 and 1 "-1", 2 and 3 "(1)"
    currency: str = ""
    currency_first: bool = False
    percent: bool = False

    @property
    def decimal_comma(self) -> bool:
        return _SEPARATORS.get(self.separators, _SEPARATORS[0])[1] == ","

    def example(self) -> str:
        """An amount written as this field wants it, to tell the user."""
        return display(self, "0.25" if self.percent else "1234.5")


# Dates of AFDate_Format (the old way, by number).
_OLD_DATES = (
    "m/d",
    "m/d/yy",
    "mm/dd/yy",
    "mm/yy",
    "d-mmm",
    "d-mmm-yy",
    "dd-mmm-yy",
    "yy-mm-dd",
    "mmm-yy",
    "mmmm-yy",
    "mmm d, yyyy",
    "mmmm d, yyyy",
    "m/d/yy h:MM tt",
    "m/d/yy HH:MM",
)


@dataclass(frozen=True)
class DateFormat:
    """A date (``AFDate_FormatEx``), with Acrobat's letters ("dd/mm/yyyy")."""

    pattern: str = "dd/mm/yyyy"

    def example(self) -> str:
        return format_date(datetime.datetime(2026, 3, 31), self.pattern)


Format = NumberFormat | DateFormat

_COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_STRING = re.compile(r"\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|\\.)*)'", re.DOTALL)


def _unquote(match: re.Match) -> str:
    text = match.group(1) if match.group(1) is not None else match.group(2)
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), text)


def _arguments(text: str) -> list[str | float | bool] | None:
    """The arguments of a call written only with texts, numbers and true/false."""
    found: list[str | float | bool] = []
    rest = text.strip()
    while rest:
        string = _STRING.match(rest)
        if string:
            found.append(_unquote(string))
            rest = rest[string.end() :]
        else:
            word = re.match(r"[+-]?\d+(?:\.\d*)?|true|false", rest)
            if not word:
                return None
            value = word.group(0)
            found.append(value == "true" if value in ("true", "false") else float(value))
            rest = rest[word.end() :]
        rest = rest.strip()
        if rest.startswith(","):
            rest = rest[1:].strip()
        elif rest:
            return None
    return found


def _only_call(script: str, names: str) -> tuple[str, list] | None:
    """(name, arguments) when the whole script is one call of a function of
    ``names`` (a pattern) with plain arguments; otherwise None."""
    text = _COMMENTS.sub(" ", script or "").strip()
    match = re.fullmatch(rf"({names})\s*\((.*)\)\s*;?", text, re.DOTALL)
    if not match:
        return None
    arguments = _arguments(match.group(2))
    return None if arguments is None else (match.group(1), arguments)


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_format(script: str | None) -> Format | None:
    """The format a field's script asks for, if it is one of the standard ones.

    Both the "format" script and the "keystroke" one say the same (Acrobat
    writes them in pairs), so either can be given.
    """
    call = _only_call(
        script or "",
        r"AF(?:Number|Percent|Date)_(?:Format|Keystroke)(?:Ex)?",
    )
    if call is None:
        return None
    name, args = call
    if name.startswith("AFNumber_"):
        if len(args) < 2:
            return None
        currency = args[4] if len(args) > 4 and isinstance(args[4], str) else ""
        return NumberFormat(
            decimals=max(0, min(10, _int(args[0], 2))),
            separators=_int(args[1]) if _int(args[1]) in _SEPARATORS else 0,
            negative=_int(args[2]) if len(args) > 2 else 0,
            currency=currency,
            currency_first=bool(args[5]) if len(args) > 5 else False,
        )
    if name.startswith("AFPercent_"):
        if not args:
            return None
        separators = _int(args[1]) if len(args) > 1 else 0
        return NumberFormat(
            decimals=max(0, min(10, _int(args[0], 2))),
            separators=separators if separators in _SEPARATORS else 0,
            percent=True,
        )
    if name.endswith("Ex"):  # AFDate_FormatEx("dd/mm/yyyy")
        if args and isinstance(args[0], str) and args[0].strip():
            return DateFormat(args[0])
        return None
    index = _int(args[0], -1) if args else -1
    return DateFormat(_OLD_DATES[index]) if 0 <= index < len(_OLD_DATES) else None


# ---- numbers ---------------------------------------------------------------------

_PLAIN_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)")


def make_number(value: str | None) -> float | None:
    """A field's value as a number, as Acrobat reads it (``AFMakeNumber``):
    "12", "12.5" or "12,5"; also an amount written with thousands
    ("1.234,50 €"), which Acrobat does not read but people write."""
    if value is None:
        return None
    text = str(value).strip().lstrip("/")
    if not text:
        return None
    plain = text.replace(",", ".", 1) if text.count(",") == 1 and "." not in text else text
    if _PLAIN_NUMBER.fullmatch(plain):
        return float(plain)
    read = read_amount(text, decimal_comma=True)
    return None if read is None else float(read)


_CURRENCY = re.compile(r"[€$£¥]|\b(?:eur|euros?|usd|gbp)\b", re.IGNORECASE)


def read_amount(text: str, decimal_comma: bool = True) -> Decimal | None:
    """What someone wrote as an amount ("1.234,5", "1234.50 €", "-12",
    "(30)", "21 %"), as a number; None if it is not one. ``decimal_comma``
    says which separator the field uses for decimals when it is not clear
    ("1.234" is a thousand two hundred... in Spain). A percentage stays as
    written (21 for "21 %")."""
    work = _CURRENCY.sub("", text or "").replace("%", "")
    work = re.sub(r"[\s  ']", "", work)
    negative = False
    if work.startswith("(") and work.endswith(")"):
        negative, work = True, work[1:-1]
    if work.startswith(("-", "+", "−")):
        negative, work = negative or work[0] in "-−", work[1:]
    elif work.endswith("-"):
        negative, work = True, work[:-1]
    if not work or not re.fullmatch(r"[\d.,]+", work) or not re.search(r"\d", work):
        return None
    dots, commas = work.count("."), work.count(",")
    if dots and commas:
        decimal = "." if work.rfind(".") > work.rfind(",") else ","
        thousands = "," if decimal == "." else "."
        if work.count(decimal) > 1 or work.rfind(thousands) > work.find(decimal):
            return None
    elif dots + commas == 0:
        decimal = None
    else:
        mark = "." if dots else ","
        if dots + commas > 1:
            decimal = None  # "1.234.567": only thousands
        elif mark == ("," if decimal_comma else "."):
            decimal = mark
        else:
            # The other separator: thousands when three digits follow ("1.234").
            before, after = work.split(mark)
            decimal = None if before and len(after) == 3 else mark
    if decimal is None:
        digits = work.replace(".", "").replace(",", "")
    else:
        whole, _, part = work.rpartition(decimal)
        whole = whole.replace(".", "").replace(",", "")
        if not part.isdigit() and part:
            return None
        digits = f"{whole or '0'}.{part or '0'}"
    if not re.fullmatch(r"\d+(?:\.\d+)?", digits):
        return None
    try:
        number = Decimal(digits)
    except InvalidOperation:
        return None
    return -number if negative else number


def number_text(number: float | Decimal | None) -> str:
    """A number as a field keeps it: "1234.5", "3", "" for none."""
    if number is None:
        return ""
    if isinstance(number, float):
        if number != number or number in (float("inf"), float("-inf")):
            return ""
        number = Decimal(repr(round(number, 10)))
    text = format(number.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _group(digits: str, mark: str) -> str:
    if not mark:
        return digits
    groups = []
    while len(digits) > 3:
        groups.insert(0, digits[-3:])
        digits = digits[:-3]
    groups.insert(0, digits)
    return mark.join(groups)


def _show_number(shape: NumberFormat, number: Decimal) -> str:
    if shape.percent:
        number *= 100
    step = Decimal(1).scaleb(-shape.decimals)
    rounded = number.quantize(step, rounding=ROUND_HALF_UP)
    negative = rounded < 0
    whole, _, part = format(abs(rounded), "f").partition(".")
    thousands, decimal = _SEPARATORS.get(shape.separators, _SEPARATORS[0])
    text = _group(whole, thousands)
    if shape.decimals:
        text += decimal + part.ljust(shape.decimals, "0")[: shape.decimals]
    if shape.percent:
        text += "%"
    elif shape.currency:
        text = shape.currency + text if shape.currency_first else text + shape.currency
    if negative:
        # negStyle 1 and 3 also paint it red; here the sign always shows.
        text = f"({text})" if shape.negative in (2, 3) else "-" + text
    return text


def display(shape: Format | None, value: str) -> str:
    """How a field with this format shows its ``value``."""
    if shape is None or not value or isinstance(shape, DateFormat):
        return value
    number = make_number(value)
    if number is None:
        return ""  # what Acrobat shows when the value is not a number
    return _show_number(shape, Decimal(repr(number)))


def editing_text(shape: Format | None, value: str) -> str:
    """What a field shows while someone writes in it: its value, with the
    decimal separator of the field ("1234,5"), a percentage as one ("21%")."""
    if not isinstance(shape, NumberFormat) or not value:
        return value
    number = make_number(value)
    if number is None:
        return value
    plain = Decimal(repr(number))
    text = number_text(plain * 100) + "%" if shape.percent else number_text(plain)
    return text.replace(".", ",") if shape.decimal_comma else text


def typed_value(shape: Format | None, text: str) -> str | None:
    """The value to keep for what someone wrote in a field with this format;
    None when it is not what the field asks for (letters in an amount, a day
    that does not exist). An empty text empties the field."""
    if shape is None:
        return text
    if not text.strip():
        return ""
    if isinstance(shape, DateFormat):
        when = read_date(text, shape.pattern)
        return None if when is None else format_date(when, shape.pattern)
    number = read_amount(text, shape.decimal_comma)
    if number is None:
        return None
    if shape.percent and "%" in text:
        number /= 100
    return number_text(number)


# ---- dates -------------------------------------------------------------------------

_MONTHS_EN = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_DAYS_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# What people write for a month, in Spanish or English (the first letters).
_MONTH_WORDS = {
    "ene": 1,
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "aug": 8,
    "sep": 9,
    "set": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
    "dec": 12,
}
_TOKENS = re.compile(r"yyyy|yy|mmmm|mmm|mm|m|dddd|ddd|dd|d|HH|H|hh|h|MM|M|ss|s|tt|t")


def format_date(when: datetime.datetime, pattern: str) -> str:
    """A date written with Acrobat's letters (as its ``util.printd``)."""

    def token(match: re.Match) -> str:
        part = match.group(0)
        hour12 = when.hour % 12 or 12
        return {
            "yyyy": f"{when.year:04d}",
            "yy": f"{when.year % 100:02d}",
            "mmmm": _MONTHS_EN[when.month - 1],
            "mmm": _MONTHS_EN[when.month - 1][:3],
            "mm": f"{when.month:02d}",
            "m": str(when.month),
            "dddd": _DAYS_EN[when.weekday()],
            "ddd": _DAYS_EN[when.weekday()][:3],
            "dd": f"{when.day:02d}",
            "d": str(when.day),
            "HH": f"{when.hour:02d}",
            "H": str(when.hour),
            "hh": f"{hour12:02d}",
            "h": str(hour12),
            "MM": f"{when.minute:02d}",
            "M": str(when.minute),
            "ss": f"{when.second:02d}",
            "s": str(when.second),
            "tt": "am" if when.hour < 12 else "pm",
            "t": "a" if when.hour < 12 else "p",
        }[part]

    return _TOKENS.sub(token, pattern)


def _order(pattern: str) -> list[str]:
    """In which order a pattern has the day, the month and the year."""
    order = []
    for match in _TOKENS.finditer(pattern):
        part = match.group(0)
        what = {"y": "y", "m": "m", "d": "d"}.get(part[0])
        if part.startswith(("ddd",)):
            continue  # a day of the week is not read
        if what and what not in order:
            order.append(what)
    for what in ("d", "m", "y"):
        if what not in order:
            order.append(what)
    return order


def read_date(
    text: str, pattern: str = "dd/mm/yyyy", today: datetime.date | None = None
) -> datetime.datetime | None:
    """A date as someone writes it ("1/2/26", "01-02-2026", "1 feb 2026",
    "01022026", "hoy"), read in the order of the field's ``pattern``; None
    if it is not a date."""
    today = today or datetime.date.today()
    words = text.strip().lower()
    if words in ("hoy", "today"):
        return datetime.datetime(today.year, today.month, today.day)
    order = _order(pattern)
    month: int | None = None
    numbers: list[str] = []
    for piece in re.findall(r"\d+|[^\W\d_]+", words):
        if piece.isdigit():
            numbers.append(piece)
            continue
        found = _MONTH_WORDS.get(piece[:3])
        if found is not None and month is None:
            month = found
        elif piece not in ("de", "del", "of", "am", "pm", "h"):
            return None
    if len(numbers) == 1 and len(numbers[0]) in (6, 8) and month is None:
        # "010226" or "01022026": cut in the order of the pattern.
        digits = numbers[0]
        year_size = len(digits) - 4
        numbers = []
        for what in order:
            size = year_size if what == "y" else 2
            numbers.append(digits[:size])
            digits = digits[size:]
    wanted = [what for what in order if not (what == "m" and month is not None)]
    values: dict[str, int] = {}
    for what, number in zip(wanted, numbers, strict=False):
        values[what] = int(number)
        if what == "y" and len(number) <= 2:
            values[what] += 2000 if int(number) < 50 else 1900
    if month is not None:
        values["m"] = month
    if "d" not in values or "m" not in values:
        return None
    values.setdefault("y", today.year)
    extra = numbers[len(wanted) :]
    hour = int(extra[0]) if extra else 0
    minute = int(extra[1]) if len(extra) > 1 else 0
    if "pm" in words and hour < 12:
        hour += 12
    try:
        return datetime.datetime(values["y"], values["m"], values["d"], hour, minute)
    except ValueError:
        return None


# ---- calculations -------------------------------------------------------------------

_SIMPLE = ("SUM", "PRD", "AVG", "MIN", "MAX")


@dataclass(frozen=True)
class Simple:
    """``AFSimple_Calculate``: one of _SIMPLE over some fields."""

    function: str
    names: tuple[str, ...]

    def fields(self) -> tuple[str, ...]:
        return self.names

    def work_out(self, values: Callable[[str], list[float | None]]) -> float | None:
        numbers = [number or 0.0 for name in self.names for number in values(name)]
        if not numbers:
            return 0.0
        if self.function == "SUM":
            return sum(numbers)
        if self.function == "AVG":
            return sum(numbers) / len(numbers)
        if self.function == "MIN":
            return min(numbers)
        if self.function == "MAX":
            return max(numbers)
        product = 1.0
        for number in numbers:
            product *= number
        return product


@dataclass(frozen=True)
class Expression:
    """Acrobat's simplified field notation: "precio * cantidad + portes".

    ``steps`` is the expression in reverse Polish order: numbers, ("field",
    name), and the operators "+", "-", "*", "/" and "neg".
    """

    steps: tuple

    def fields(self) -> tuple[str, ...]:
        return tuple(step[1] for step in self.steps if isinstance(step, tuple))

    def work_out(self, values: Callable[[str], list[float | None]]) -> float | None:
        stack: list[float] = []
        for step in self.steps:
            if isinstance(step, tuple):
                stack.append(sum(number or 0.0 for number in values(step[1])))
            elif isinstance(step, float):
                stack.append(step)
            elif step == "neg":
                stack.append(-stack.pop())
            else:
                right, left = stack.pop(), stack.pop()
                if step == "+":
                    stack.append(left + right)
                elif step == "-":
                    stack.append(left - right)
                elif step == "*":
                    stack.append(left * right)
                elif right == 0:
                    return None  # nothing sensible to show
                else:
                    stack.append(left / right)
        return stack[0] if len(stack) == 1 else None


Calculation = Simple | Expression

_NOTATION = re.compile(r"/\*\*\s*BVCALC(.*?)EVCALC\s*\*\*/", re.DOTALL)
_SIMPLE_CALL = re.compile(r"AFSimple_Calculate\s*\((.*)\)\s*;?", re.DOTALL)


def _tokens(text: str) -> list | None:
    """The pieces of a simplified field notation: numbers, names, operators."""
    found: list = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
        elif char in "+-*/()":
            found.append(char)
            index += 1
        else:
            name = []
            while index < len(text) and not text[index].isspace() and text[index] not in "+-*/()":
                if text[index] == "\\" and index + 1 < len(text):
                    index += 1  # an escaped letter belongs to the name ("Precio\ 1")
                name.append(text[index])
                index += 1
            word = "".join(name)
            if re.fullmatch(r"\d+(?:\.\d*)?|\.\d+", word):
                found.append(float(word))
            else:
                found.append(("field", word))
    return found


def _parse_notation(text: str) -> Expression | None:
    tokens = _tokens(text)
    if not tokens:
        return None
    steps: list = []
    position = 0

    def peek():
        return tokens[position] if position < len(tokens) else None

    def take():
        nonlocal position
        position += 1
        return tokens[position - 1]

    def term_list() -> bool:  # sum := product (("+"|"-") product)*
        if not product():
            return False
        while peek() in ("+", "-"):
            operator = take()
            if not product():
                return False
            steps.append(operator)
        return True

    def product() -> bool:
        if not unary():
            return False
        while peek() in ("*", "/"):
            operator = take()
            if not unary():
                return False
            steps.append(operator)
        return True

    def unary() -> bool:
        if peek() == "-":
            take()
            if not unary():
                return False
            steps.append("neg")
            return True
        if peek() == "+":
            take()
            return unary()
        token = peek()
        if token == "(":
            take()
            if not term_list() or peek() != ")":
                return False
            take()
            return True
        if isinstance(token, (float, tuple)):
            steps.append(take())
            return True
        return False

    if not term_list() or position != len(tokens):
        return None
    return Expression(tuple(steps))


def parse_calculation(script: str | None) -> Calculation | None:
    """The calculation a field's script does, if it is one of the standard ones."""
    if not script:
        return None
    notation = _NOTATION.search(script)
    if notation:
        return _parse_notation(notation.group(1).strip())
    text = _COMMENTS.sub(" ", script).strip()
    match = _SIMPLE_CALL.fullmatch(text)
    if not match:
        return None
    inside = match.group(1).strip()
    first = _STRING.match(inside)
    if not first or _unquote(first).upper() not in _SIMPLE:
        return None
    rest = inside[first.end() :].strip()
    if not rest.startswith(","):
        return None
    rest = rest[1:].strip()
    array = re.fullmatch(r"(?:new\s+Array\s*\((.*)\)|\[(.*)\])", rest, re.DOTALL)
    if array:
        listed = array.group(1) if array.group(1) is not None else array.group(2)
        names = _arguments(listed)
        if names is None or not all(isinstance(name, str) for name in names):
            return None
    else:
        one = _STRING.fullmatch(rest)
        if not one:
            return None
        names = [name.strip() for name in _unquote(one).split(",")]
    names = tuple(name for name in names if name)
    return Simple(_unquote(first).upper(), names) if names else None


# ---- the fields of a document ------------------------------------------------------------


def _ref(text: str) -> int | None:
    match = re.fullmatch(r"\s*(\d+)\s+\d+\s+R\s*", text or "")
    return int(match.group(1)) if match else None


def _refs(text: str) -> list[int]:
    return [int(number) for number in re.findall(r"(\d+)\s+\d+\s+R", text or "")]


def _script_at(doc, xref: int, action: str) -> str | None:
    """The JavaScript of an action ("C" calculate, "F" format, "K" keystroke)
    of one object, if it has one."""
    kind, value = doc.xref_get_key(xref, f"AA/{action}/JS")
    if kind == "string":
        return value
    if kind == "xref":
        stream = _ref(value)
        if stream is not None:
            try:
                return (doc.xref_stream(stream) or b"").decode("utf-8", "replace")
            except Exception:
                return None
    return None


def script(doc, xref: int, action: str) -> str | None:
    """The JavaScript of an action of a widget or of the field it belongs to."""
    for _step in range(20):
        found = _script_at(doc, xref, action)
        if found is not None:
            return found
        kind, parent = doc.xref_get_key(xref, "Parent")
        if kind != "xref" or _ref(parent) is None:
            return None
        xref = _ref(parent)
    return None


def field_format(doc, xref: int) -> Format | None:
    """The format of the field a widget (or field) ``xref`` belongs to."""
    return parse_format(script(doc, xref, "F")) or parse_format(script(doc, xref, "K"))


def calculated_fields(doc) -> list[int]:
    """The fields that are worked out, in the order to work them out (/CO)."""
    try:
        kind, value = doc.xref_get_key(doc.pdf_catalog(), "AcroForm/CO")
    except Exception:
        return []
    return _refs(value) if kind == "array" else []


def field_calculation(doc, xref: int) -> Calculation | None:
    return parse_calculation(script(doc, xref, "C"))


@dataclass
class _Field:
    xref: int  # the field object (with its name)
    value: str
    widgets: list[int]


def _text(doc, xref: int, key: str) -> str | None:
    kind, value = doc.xref_get_key(xref, key)
    if kind == "string":
        return value
    if kind == "name":
        return value.lstrip("/")
    if kind in ("int", "real"):
        return value
    return None


def _form(doc) -> dict[str, _Field]:
    """Every field of the form with a value, by its whole name ("a.b.c")."""
    found: dict[str, _Field] = {}
    kind, roots = doc.xref_get_key(doc.pdf_catalog(), "AcroForm/Fields")
    if kind != "array":
        return found
    seen: set[int] = set()

    def walk(xref: int, prefix: str, inherited: str | None) -> None:
        if xref in seen or len(seen) > 20000:
            return
        seen.add(xref)
        part = _text(doc, xref, "T")
        name = f"{prefix}.{part}" if prefix and part is not None else (part or prefix)
        value = _text(doc, xref, "V")
        if value is None:
            value = inherited
        kids = _refs(doc.xref_get_key(xref, "Kids")[1]) if part is not None else []
        named_kids = [kid for kid in kids if doc.xref_get_key(kid, "T")[0] != "null"]
        if part is not None and not named_kids:
            widgets = [kid for kid in kids if doc.xref_get_key(kid, "T")[0] == "null"]
            found[name] = _Field(xref, value or "", widgets or [xref])
            return
        for kid in named_kids:
            walk(kid, name, value)

    for root in _refs(roots):
        walk(root, "", None)
    return found


def _values_of(form: dict[str, _Field], name: str) -> list[float | None]:
    """The numbers of a field, or of every field under it ("linea" → linea.1…)."""
    if name in form:
        return [make_number(form[name].value)]
    under = [field for whole, field in form.items() if whole.startswith(name + ".")]
    return [make_number(field.value) for field in under]


def _page_numbers(doc) -> dict[int, int]:
    return {doc.page_xref(number): number for number in range(doc.page_count)}


def write_value(doc, widget, value: str) -> None:
    """Give a text field a value, drawing it with its format if it has one
    (the value stays plain: "1234.5" shows "1.234,50 €")."""
    import pymupdf

    from app.core.forms import field_object

    shape = field_format(doc, widget.xref)
    shown = display(shape, value)
    owner = field_object(doc, widget.xref)
    if not shown:
        doc.xref_set_key(owner, "V", "()")
        widget.field_value = ""
    else:
        widget.field_value = shown
    widget.update()
    if shown != value or not shown:
        doc.xref_set_key(owner, "V", pymupdf.get_pdf_str(value) if value else "()")


def recalculate(doc) -> list[int]:
    """Work out again the fields the form calculates (totals, sums…), in
    Acrobat's order, and draw them. The pages where something changed.

    Only standard calculations are done (see the module description). A
    document without them is not touched, nor read beyond its catalog.
    """
    order = calculated_fields(doc)
    if not order:
        return []
    form = _form(doc)
    names = {field.xref: name for name, field in form.items()}
    pages: dict[int, int] | None = None
    changed: set[int] = set()
    for xref in order:
        name = names.get(xref)
        if name is None:
            continue
        calculation = field_calculation(doc, xref)
        if calculation is None:
            continue
        if name in calculation.fields():
            continue  # a total of itself: nothing sensible
        result = calculation.work_out(lambda wanted: _values_of(form, wanted))
        value = number_text(result)
        field = form[name]
        if value == field.value:
            continue
        field.value = value
        if pages is None:
            pages = _page_numbers(doc)
        drawn = False
        for widget_xref in field.widgets:
            kind, page_ref = doc.xref_get_key(widget_xref, "P")
            number = pages.get(_ref(page_ref) or -1) if kind == "xref" else None
            numbers = [number] if number is not None else range(doc.page_count)
            for page_number in numbers:
                page = doc[page_number]
                widget = next((w for w in page.widgets() or () if w.xref == widget_xref), None)
                if widget is None:
                    continue
                write_value(doc, widget, value)
                changed.add(page_number)
                drawn = True
                break
        if not drawn:  # no box of it was found on a page: the value at least
            doc.xref_set_key(field.xref, "V", f"({value})" if value else "()")
    return sorted(changed)
