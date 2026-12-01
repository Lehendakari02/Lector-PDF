"""«Números de página y marca de agua»: what goes on the pages, seen before."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QRadioButton,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.core import page_marks
from app.core.page_marks import (
    BOTTOM_CENTER,
    NUMBER_STYLES,
    PAGE,
    POINTS_PER_CM,
    TOTAL,
    WATERMARK_COLOR,
    WATERMARK_SIZES,
    PageMarks,
    Watermark,
)

SETTING = "numeros_y_marca"  # what was chosen last time
PREVIEW_WIDTH = 260

# Words offered for the watermark; any other can be written.
WATERMARK_WORDS = (
    "COPIA",
    "BORRADOR",
    "CONFIDENCIAL",
    "ORIGINAL",
    "NO VÁLIDO",
    "ANULADO",
    "MUESTRA",
    "URGENTE",
)
COLORS = {
    "gris": WATERMARK_COLOR,
    "rojo": (0.8, 0.1, 0.1),
    "azul": (0.1, 0.25, 0.75),
    "negro": (0.0, 0.0, 0.0),
}
SIDES = ("left", "center", "right")


def _place_names(tr) -> dict[str, str]:
    return {
        "bottom-center": tr("Abajo, en el centro"),
        "bottom-right": tr("Abajo, a la derecha"),
        "bottom-left": tr("Abajo, a la izquierda"),
        "top-center": tr("Arriba, en el centro"),
        "top-right": tr("Arriba, a la derecha"),
        "top-left": tr("Arriba, a la izquierda"),
    }


class PageMarksDialog(QDialog):
    """After ``exec()`` returns ``Accepted``: ``order()`` is what to do
    (with ``removing`` True, take away the ones there are).

    ``path`` and ``password`` are those of the document, to show how a page
    will look; ``count`` is how many pages it has, ``page`` the one being read.
    """

    def __init__(
        self,
        parent: QWidget | None,
        path: Path | None,
        password: str | None,
        count: int,
        has_marks: bool,
        remembered: dict | None = None,
        name: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Números de página y marca de agua"))
        self.path, self.password, self.count, self.name = path, password, count, name
        self.removing = False
        remembered = remembered if isinstance(remembered, dict) else {}

        intro = QLabel(
            self.tr(
                "Se escriben en las páginas y se ven igual en cualquier programa, también al "
                "imprimir. Si luego añades o quitas páginas, ponlos otra vez: se cambian los "
                "de antes, no se escriben encima. Deshacer los quita."
            )
        )
        intro.setWordWrap(True)

        # ---- page numbers
        self.numbers = QCheckBox(self.tr("&Numerar las páginas"))
        self.numbers.setChecked(remembered.get("numerar", True) is not False)
        self.number_place = QComboBox()
        for place, label in _place_names(self.tr).items():
            self.number_place.addItem(label, place)
        self._select(self.number_place, remembered.get("donde", BOTTOM_CENTER))
        self.number_style = QComboBox()
        styles = [self.tr(style) for style in NUMBER_STYLES]  # «Page {página} of {total}»
        for style in styles:
            self.number_style.addItem(page_marks.page_number_text(style), style)
        self._select(self.number_style, remembered.get("como", styles[2]))
        numbers_box = QGroupBox(self.tr("Números de página"))
        numbers_form = QFormLayout(numbers_box)
        numbers_form.addRow(self.numbers)
        numbers_form.addRow(self.tr("&Dónde:"), self.number_place)
        numbers_form.addRow(self.tr("&Cómo:"), self.number_style)

        # ---- header and footer
        self.header = QLineEdit(str(remembered.get("encabezado", "")))
        self.footer = QLineEdit(str(remembered.get("pie", "")))
        self.header_side = self._side_box(remembered.get("lado_encabezado", "left"))
        self.footer_side = self._side_box(remembered.get("lado_pie", "left"))
        texts_box = QGroupBox(self.tr("Encabezado y pie"))
        texts_grid = QGridLayout(texts_box)
        for row, (label, edit, side) in enumerate(
            (
                (self.tr("&Arriba:"), self.header, self.header_side),
                (self.tr("Aba&jo:"), self.footer, self.footer_side),
            )
        ):
            edit.setPlaceholderText(self.tr("Por ejemplo: Contrato de alquiler"))
            edit.setMinimumWidth(220)
            edit.setAccessibleName(label.replace("&", "").rstrip(":"))
            tag = QLabel(label)
            tag.setBuddy(edit)
            beside = QHBoxLayout()
            beside.addWidget(side, 1)
            beside.addWidget(self._insert_button(edit))
            texts_grid.addWidget(tag, 2 * row, 0)
            texts_grid.addWidget(edit, 2 * row, 1)
            texts_grid.addLayout(beside, 2 * row + 1, 1)
        texts_grid.setColumnStretch(1, 1)

        # ---- watermark
        self.watermark = QCheckBox(self.tr("Poner una &marca de agua"))
        self.watermark.setChecked(remembered.get("marca", False) is True)
        self.word = QComboBox()
        self.word.setEditable(True)
        self.word.addItems(WATERMARK_WORDS)
        self.word.setCurrentText(str(remembered.get("texto_marca", WATERMARK_WORDS[0])))
        self.word.setAccessibleName(self.tr("Texto de la marca de agua"))
        self.diagonal = QRadioButton(self.tr("En dia&gonal"))
        self.level = QRadioButton(self.tr("&Horizontal"))
        direction = QButtonGroup(self)
        for button in (self.diagonal, self.level):
            direction.addButton(button)
        (self.diagonal if remembered.get("diagonal", True) is not False else self.level).setChecked(
            True
        )
        self.mark_size = QComboBox()
        size_names = (self.tr("Pequeña"), self.tr("Mediana"), self.tr("Grande"))
        for label, value in zip(size_names, WATERMARK_SIZES, strict=True):
            self.mark_size.addItem(label, value)
        self._select(self.mark_size, remembered.get("tamano_marca", WATERMARK_SIZES[1]))
        self.color = QComboBox()
        for key, label in (
            ("gris", self.tr("Gris")),
            ("rojo", self.tr("Rojo")),
            ("azul", self.tr("Azul")),
            ("negro", self.tr("Negro")),
        ):
            self.color.addItem(label, key)
        self._select(self.color, remembered.get("color_marca", "gris"))
        self.strength = QSlider(Qt.Orientation.Horizontal)
        self.strength.setRange(10, 80)
        self.strength.setSingleStep(5)
        self.strength.setPageStep(10)
        self.strength.setValue(self._number(remembered.get("intensidad"), 30, 10, 80))
        self.strength.setAccessibleName(self.tr("Intensidad de la marca de agua"))
        self.strength.setToolTip(
            self.tr("Más suave deja leer mejor lo que hay debajo; más fuerte se ve más.")
        )
        mark_box = QGroupBox(self.tr("Marca de agua"))
        mark_form = QFormLayout(mark_box)
        mark_form.addRow(self.watermark)
        mark_form.addRow(self.tr("&Texto:"), self.word)
        directions = QHBoxLayout()
        directions.addWidget(self.diagonal)
        directions.addWidget(self.level)
        directions.addStretch(1)
        mark_form.addRow(self.tr("Dirección:"), directions)
        mark_form.addRow(self.tr("Tama&ño:"), self.mark_size)
        mark_form.addRow(self.tr("Co&lor:"), self.color)
        mark_form.addRow(self.tr("&Intensidad:"), self.strength)

        # ---- pages and letters
        self.every_page = QRadioButton(self.tr("&Todas las páginas"))
        self.some_pages = QRadioButton(self.tr("De&sde la"))
        pages_group = QButtonGroup(self)
        pages_group.addButton(self.every_page)
        pages_group.addButton(self.some_pages)
        self.every_page.setChecked(True)
        self.first_page = QSpinBox()
        self.first_page.setRange(1, max(1, count))
        self.last_page = QSpinBox()
        self.last_page.setRange(1, max(1, count))
        self.last_page.setValue(max(1, count))
        self.first_page.setAccessibleName(self.tr("Primera página"))
        self.last_page.setAccessibleName(self.tr("Última página"))
        self.start = QSpinBox()
        self.start.setRange(0, 99999)
        self.start.setValue(1)
        self.start.setAccessibleName(self.tr("Número de la primera página"))
        self.font_size = QSpinBox()
        self.font_size.setRange(6, 36)
        self.font_size.setSuffix(" pt")
        self.font_size.setValue(self._number(remembered.get("letra"), 10, 6, 36))
        self.distance = QDoubleSpinBox()
        self.distance.setRange(0.3, 5.0)
        self.distance.setSingleStep(0.1)
        self.distance.setDecimals(1)
        self.distance.setSuffix(" cm")
        try:
            self.distance.setValue(float(remembered.get("distancia", 1.0)))
        except (TypeError, ValueError):
            self.distance.setValue(1.0)
        range_row = QHBoxLayout()
        range_row.addWidget(self.some_pages)
        range_row.addWidget(self.first_page)
        range_row.addWidget(QLabel(self.tr("hasta la")))
        range_row.addWidget(self.last_page)
        range_row.addStretch(1)
        pages_box = QGroupBox(self.tr("Páginas y letra"))
        pages_form = QFormLayout(pages_box)
        pages_form.addRow(self.every_page)
        pages_form.addRow(range_row)
        pages_form.addRow(self.tr("La primera lleva el &número:"), self.start)
        pages_form.addRow(self.tr("Tamaño de la l&etra:"), self.font_size)
        pages_form.addRow(self.tr("Distancia al b&orde:"), self.distance)

        # ---- how it looks
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setMinimumSize(PREVIEW_WIDTH, int(PREVIEW_WIDTH * 1.42))
        self.picture.setAccessibleName(self.tr("Cómo queda la primera página"))
        self.picture_title = QLabel()
        self.picture_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        seen = QVBoxLayout()
        seen.addWidget(self.picture_title)
        seen.addWidget(self.picture, 1)
        seen.addStretch(1)

        left, right = QVBoxLayout(), QVBoxLayout()
        for column, boxes in ((left, (numbers_box, texts_box)), (right, (mark_box, pages_box))):
            for box in boxes:
                column.addWidget(box)
            column.addStretch(1)
        middle = QHBoxLayout()
        middle.addLayout(left, 1)
        middle.addLayout(right, 1)
        middle.addLayout(seen)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.put_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.put_button.setText(self.tr("&Poner"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Cancelar"))
        self.remove_button = QPushButton(self.tr("&Quitar los que hay"))
        self.remove_button.setToolTip(
            self.tr(
                "Quita los números, el encabezado, el pie y la marca de agua puestos con "
                "este programa."
            )
        )
        self.remove_button.clicked.connect(self._remove)
        buttons.addButton(self.remove_button, QDialogButtonBox.ButtonRole.ResetRole)
        self.remove_button.setVisible(has_marks)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(middle)
        layout.addWidget(buttons)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._show_preview)
        for signal in (
            self.numbers.toggled,
            self.number_place.currentIndexChanged,
            self.number_style.currentIndexChanged,
            self.header.textChanged,
            self.footer.textChanged,
            self.header_side.currentIndexChanged,
            self.footer_side.currentIndexChanged,
            self.watermark.toggled,
            self.word.currentTextChanged,
            self.diagonal.toggled,
            self.mark_size.currentIndexChanged,
            self.color.currentIndexChanged,
            self.strength.valueChanged,
            self.some_pages.toggled,
            self.first_page.valueChanged,
            self.last_page.valueChanged,
            self.start.valueChanged,
            self.font_size.valueChanged,
            self.distance.valueChanged,
        ):
            signal.connect(self._changed)
        self._changed()
        self._show_preview()

    # ---- pieces

    @staticmethod
    def _select(box: QComboBox, data) -> None:
        index = box.findData(data)
        if index >= 0:
            box.setCurrentIndex(index)

    @staticmethod
    def _number(value, default: int, lowest: int, highest: int) -> int:
        try:
            return max(lowest, min(highest, int(value)))
        except (TypeError, ValueError):
            return default

    def _side_box(self, side) -> QComboBox:
        box = QComboBox()
        for key, label in zip(
            SIDES,
            (self.tr("A la izquierda"), self.tr("En el centro"), self.tr("A la derecha")),
            strict=True,
        ):
            box.addItem(label, key)
        self._select(box, side)
        box.setAccessibleName(self.tr("Dónde va el texto"))
        return box

    def _insert_button(self, edit: QLineEdit) -> QToolButton:
        """«Añadir»: the number of the page, the total, today's date or the
        name of the document, put where the cursor is."""
        button = QToolButton()
        button.setText(self.tr("Añadir"))
        button.setToolTip(self.tr("Añadir el número de página, la fecha o el nombre"))
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(button)
        for label, text in (
            (self.tr("Número de página"), PAGE),
            (self.tr("Número de páginas en total"), TOTAL),
            (self.tr("Fecha de hoy"), date.today().strftime("%d/%m/%Y")),
            (self.tr("Nombre del documento"), self.name),
        ):
            if text:
                action = menu.addAction(label)
                action.triggered.connect(lambda _=False, e=edit, t=text: e.insert(t))
        button.setMenu(menu)
        return button

    # ---- answers

    def _range(self) -> tuple[int, int]:
        if self.every_page.isChecked() or self.count <= 0:
            return 0, max(0, self.count - 1)
        first, last = self.first_page.value() - 1, self.last_page.value() - 1
        return min(first, last), max(first, last)

    def order(self) -> PageMarks:
        """What the choices put on the pages (empty when ``removing``)."""
        if self.removing:
            return page_marks.remove_all(self.count)
        pairs = []
        if self.numbers.isChecked():
            pairs.append((self.number_place.currentData(), self.number_style.currentData()))
        pairs.append((f"top-{self.header_side.currentData()}", self.header.text()))
        pairs.append((f"bottom-{self.footer_side.currentData()}", self.footer.text()))
        watermark = None
        word = " ".join(self.word.currentText().split())
        if self.watermark.isChecked() and word:
            watermark = Watermark(
                word,
                COLORS.get(self.color.currentData(), WATERMARK_COLOR),
                self.strength.value() / 100,
                self.diagonal.isChecked(),
                float(self.mark_size.currentData()),
            )
        first, last = self._range()
        return PageMarks(
            texts=page_marks.place_texts(pairs),
            watermark=watermark,
            first=first,
            last=last,
            start=self.start.value(),
            font_size=float(self.font_size.value()),
            distance=self.distance.value() * POINTS_PER_CM,
            count=self.count,
        )

    def remembered_choice(self) -> dict:
        return {
            "numerar": self.numbers.isChecked(),
            "donde": self.number_place.currentData(),
            "como": self.number_style.currentData(),
            "encabezado": self.header.text(),
            "lado_encabezado": self.header_side.currentData(),
            "pie": self.footer.text(),
            "lado_pie": self.footer_side.currentData(),
            "marca": self.watermark.isChecked(),
            "texto_marca": self.word.currentText(),
            "diagonal": self.diagonal.isChecked(),
            "tamano_marca": self.mark_size.currentData(),
            "color_marca": self.color.currentData(),
            "intensidad": self.strength.value(),
            "letra": self.font_size.value(),
            "distancia": self.distance.value(),
        }

    def _changed(self, *_args) -> None:
        numbers = self.numbers.isChecked()
        self.number_place.setEnabled(numbers)
        self.number_style.setEnabled(numbers)
        mark = self.watermark.isChecked()
        mark_widgets = (self.word, self.diagonal, self.level, self.mark_size, self.color)
        for widget in (*mark_widgets, self.strength):
            widget.setEnabled(mark)
        some = self.some_pages.isChecked()
        self.first_page.setEnabled(some)
        self.last_page.setEnabled(some)
        self.put_button.setEnabled(not self.order().empty)
        self._timer.start()

    def _show_preview(self) -> None:
        order = self.order()
        first = order.first
        self.picture_title.setText(self.tr("Página {0}").format(first + 1))
        if self.path is None:
            return
        try:
            png = page_marks.preview(self.path, self.password, first, order, PREVIEW_WIDTH)
        except Exception as error:  # a damaged file: the window still works
            self.picture.setText(self.tr("No se puede enseñar la página."))
            self.picture.setToolTip(str(error))
            return
        picture = QPixmap()
        picture.loadFromData(png, "PNG")
        self.picture.setPixmap(picture)

    def _remove(self) -> None:
        self.removing = True
        self.accept()
