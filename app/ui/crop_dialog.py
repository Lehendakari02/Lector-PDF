"""«Recortar páginas»: what to cut off and from which pages (see ``app.core.crop``)."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from app.core.printing import PageRangeError, parse_pages

SETTING = "recortar"  # the way and the measures chosen last time
POINTS_PER_MM = 72 / 25.4
AUTO, ROOM, WHOLE = "auto", "room", "whole"
AIR_MM = 6  # paper left around what is printed, unless chosen otherwise


@dataclass(frozen=True)
class CropChoice:
    pages: list[int]  # counting from 0
    how: tuple  # ("auto", room), ("room", left, top, right, bottom) in points, or ("whole",)


class CropDialog(QDialog):
    """``choice`` holds the answer after ``exec`` accepted, or None."""

    def __init__(
        self,
        page: int,
        page_count: int,
        remembered: object = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._page, self._page_count = page, page_count
        self.choice: CropChoice | None = None
        self.setWindowTitle(self.tr("Recortar páginas"))
        self.setMinimumWidth(460)
        stored = remembered if isinstance(remembered, dict) else {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(8)

        layout.addWidget(QLabel(self.tr("<b>Qué quitar</b>")))
        self.way_group = QButtonGroup(self)
        self.auto_button = QRadioButton(self.tr("Los márgenes &blancos (hasta lo impreso)"))
        self.room_button = QRadioButton(self.tr("Esta &medida de cada lado (milímetros):"))
        self.whole_button = QRadioButton(self.tr("&Nada: ver la página entera otra vez"))
        for button in (self.auto_button, self.room_button, self.whole_button):
            self.way_group.addButton(button)
            layout.addWidget(button)
            if button is self.auto_button:
                layout.addLayout(self._air(stored))
            if button is self.room_button:
                layout.addLayout(self._measures(stored))
        way = stored.get("modo")
        (self.room_button if way == ROOM else self.auto_button).setChecked(True)

        layout.addWidget(QLabel(self.tr("<b>Páginas</b>")))
        self.page_group = QButtonGroup(self)
        self.this_page = QRadioButton(self.tr("Solo es&ta página ({0})").format(page + 1))
        self.all_pages = QRadioButton(self.tr("&Todas ({0})").format(page_count))
        self.some_pages = QRadioButton(self.tr("&Estas páginas:"))
        self.pages_edit = QLineEdit()
        self.pages_edit.setAccessibleName(self.tr("Páginas que se recortan"))
        self.pages_edit.setPlaceholderText(self.tr("Por ejemplo: 1-5, 8, 12-"))
        self.pages_edit.textEdited.connect(lambda _text: self.some_pages.setChecked(True))
        for button in (self.this_page, self.all_pages, self.some_pages):
            self.page_group.addButton(button)
        self.all_pages.setChecked(True)
        layout.addWidget(self.this_page)
        layout.addWidget(self.all_pages)
        row = QHBoxLayout()
        row.addWidget(self.some_pages)
        row.addWidget(self.pages_edit, 1)
        layout.addLayout(row)

        note = QLabel(
            self.tr(
                "Lo recortado se esconde en todos los lectores, al ver y al imprimir, "
                "pero sigue dentro del archivo. Para quitar datos de verdad, usa "
                "«Tapar datos». Deshacer lo vuelve a enseñar."
            )
        )
        note.setObjectName("dialogNote")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.problem = QLabel()
        self.problem.setObjectName("dialogError")
        self.problem.setWordWrap(True)
        self.problem.hide()
        layout.addWidget(self.problem)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Recortar"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Cancelar"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _air(self, stored: dict) -> QHBoxLayout:
        """How much paper stays around what is printed (6 mm unless changed)."""
        row = QHBoxLayout()
        row.setContentsMargins(28, 0, 0, 4)
        label = QLabel(self.tr("Dejar alrededor:"))
        self.air_box = QDoubleSpinBox()
        self.air_box.setRange(0, 100)
        self.air_box.setDecimals(0)
        self.air_box.setSuffix(" mm")
        self.air_box.setAccessibleName(self.tr("Margen que se deja alrededor de lo impreso"))
        self.air_box.setToolTip(
            self.tr("Papel blanco que queda alrededor del texto. 0 lo deja pegado al texto.")
        )
        value = stored.get("aire", AIR_MM)
        self.air_box.setValue(float(value) if isinstance(value, int | float) else AIR_MM)
        self.air_box.valueChanged.connect(lambda _value: self.auto_button.setChecked(True))
        label.setBuddy(self.air_box)
        row.addWidget(label)
        row.addWidget(self.air_box)
        row.addStretch(1)
        return row

    def _measures(self, stored: dict) -> QGridLayout:
        grid = QGridLayout()
        grid.setContentsMargins(28, 0, 0, 4)
        grid.setHorizontalSpacing(10)
        self.measure_boxes: dict[str, QDoubleSpinBox] = {}
        sides = (
            ("izquierda", self.tr("Izquierda:")),
            ("arriba", self.tr("Arriba:")),
            ("derecha", self.tr("Derecha:")),
            ("abajo", self.tr("Abajo:")),
        )
        for index, (key, name) in enumerate(sides):
            box = QDoubleSpinBox()
            box.setRange(0, 1000)
            box.setDecimals(0)
            box.setSuffix(" mm")
            box.setAccessibleName(name.rstrip(":"))
            value = stored.get(key, 10)
            box.setValue(float(value) if isinstance(value, int | float) else 10.0)
            box.valueChanged.connect(lambda _value: self.room_button.setChecked(True))
            self.measure_boxes[key] = box
            grid.addWidget(QLabel(name), index // 2, (index % 2) * 2)
            grid.addWidget(box, index // 2, (index % 2) * 2 + 1)
        return grid

    def remembered(self) -> dict:
        """What to keep for the next time: the way and the measures."""
        kept = {key: box.value() for key, box in self.measure_boxes.items()}
        kept["modo"] = ROOM if self.room_button.isChecked() else AUTO
        kept["aire"] = self.air_box.value()
        return kept

    def pages(self) -> list[int]:
        if self.this_page.isChecked():
            return [self._page]
        if self.all_pages.isChecked():
            return list(range(self._page_count))
        return parse_pages(self.pages_edit.text(), self._page_count)

    def accept(self) -> None:
        try:
            pages = self.pages()
        except PageRangeError:
            self.problem.setText(
                self.tr("No entiendo esas páginas. Escribe, por ejemplo: 1-5, 8, 12-")
            )
            self.problem.show()
            return
        if self.whole_button.isChecked():
            how: tuple = (WHOLE,)
        elif self.auto_button.isChecked():
            how = (AUTO, self.air_box.value() * POINTS_PER_MM)
        else:
            sizes = [
                self.measure_boxes[key].value() * POINTS_PER_MM
                for key in ("izquierda", "arriba", "derecha", "abajo")
            ]
            if not any(sizes):
                self.problem.setText(self.tr("Pon cuántos milímetros quitar de algún lado."))
                self.problem.show()
                return
            how = (ROOM, *sizes)
        self.choice = CropChoice(pages, how)
        super().accept()
