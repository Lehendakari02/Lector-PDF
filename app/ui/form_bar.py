"""The strip over the pages while a form is made («Crear formulario», R.9).

It holds what Acrobat's «Preparar formulario» bar holds: the kinds of field
to put (one at a time, chosen with a click), «Seleccionar» to pick and move
what is there, «Buscar huecos» to put fields in the gaps of the page or of
the whole document, what can be done with the picked field, and
«Terminar». Every button has its name written, not only an icon.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QToolButton,
    QWidget,
)

from app.core.form_design import CHECK, COMBO, DATE, LIST, RADIO, SIGNATURE, TEXT

SELECT = ""


class FormBar(QFrame):
    """``kind_chosen(kind)``: a kind of field to put ("" to pick); the rest
    say which button was pressed."""

    kind_chosen = Signal(str)
    find_wanted = Signal(bool)  # True: the whole document; False: the page in view
    change_wanted = Signal()
    remove_wanted = Signal()
    try_wanted = Signal()  # leave it and fill the form to see how it works
    help_wanted = Signal()
    done_wanted = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("formBar")
        self.setAccessibleName(self.tr("Crear formulario"))
        # In a narrow window the row slides sideways instead of making the
        # window wider.
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setStyleSheet(
            "QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }"
        )
        content = QWidget()
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)
        layout = QHBoxLayout(content)
        layout.setContentsMargins(12, 4, 10, 4)
        layout.setSpacing(4)
        title = QLabel(self.tr("Crear formulario:"))
        title.setObjectName("formBarTitle")
        layout.addWidget(title)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.kind_buttons: dict[str, QPushButton] = {}
        kinds = (
            (SELECT, self.tr("Seleccionar"), self.tr("Elegir, mover y cambiar los campos (Esc)")),
            (TEXT, self.tr("Texto"), self.tr("Una caja para escribir")),
            (CHECK, self.tr("Casilla"), self.tr("Una casilla para marcar")),
            (
                RADIO,
                self.tr("Opción"),
                self.tr("Opciones de las que solo se puede marcar una (pon varias seguidas)"),
            ),
            (COMBO, self.tr("Desplegable"), self.tr("Una lista que se despliega para elegir")),
            (LIST, self.tr("Lista"), self.tr("Una lista a la vista para elegir")),
            (DATE, self.tr("Fecha"), self.tr("Una caja para una fecha, con su formato")),
            (SIGNATURE, self.tr("Firma"), self.tr("Un hueco para firmar con certificado")),
        )
        for kind, name, tip in kinds:
            button = QPushButton(name)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.setAccessibleDescription(tip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.clicked.connect(lambda _checked=False, k=kind: self.kind_chosen.emit(k))
            self.group.addButton(button)
            self.kind_buttons[kind] = button
            layout.addWidget(button)
        self.kind_buttons[SELECT].setChecked(True)
        layout.addSpacing(10)

        self.find_button = QToolButton()
        self.find_button.setText(self.tr("Buscar huecos"))
        self.find_button.setToolTip(
            self.tr("Poner un campo en cada línea, recuadro o casilla vacía del documento")
        )
        self.find_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.find_button.setCursor(Qt.CursorShape.PointingHandCursor)
        menu = QMenu(self.find_button)
        menu.addAction(self.tr("En todo el documento")).triggered.connect(
            lambda _checked=False: self.find_wanted.emit(True)
        )
        menu.addAction(self.tr("Solo en esta página")).triggered.connect(
            lambda _checked=False: self.find_wanted.emit(False)
        )
        self.find_button.setMenu(menu)
        self.find_button.clicked.connect(lambda _checked=False: self.find_wanted.emit(True))
        layout.addWidget(self.find_button)

        self.change_button = QPushButton(self.tr("Cambiar…"))
        self.change_button.setToolTip(
            self.tr("Nombre, opciones, obligatorio y demás del campo elegido (Intro)")
        )
        self.change_button.clicked.connect(self.change_wanted)
        self.remove_button = QPushButton(self.tr("Quitar"))
        self.remove_button.setToolTip(self.tr("Quitar el campo elegido (Supr)"))
        self.remove_button.clicked.connect(self.remove_wanted)
        for button in (self.change_button, self.remove_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            layout.addWidget(button)
        self.progress = QLabel()
        self.progress.setObjectName("bannerMessage")
        layout.addWidget(self.progress)
        layout.addStretch(1)
        self.try_button = QPushButton(self.tr("Probar"))
        self.try_button.setToolTip(self.tr("Dejar de crear y rellenar el formulario para probarlo"))
        self.try_button.clicked.connect(self.try_wanted)
        self.help_button = QPushButton(self.tr("Ayuda"))
        self.help_button.setToolTip(self.tr("Cómo se crea un formulario (F1)"))
        self.help_button.clicked.connect(self.help_wanted)
        self.done_button = QPushButton(self.tr("Terminar"))
        self.done_button.setObjectName("bannerMainButton")
        self.done_button.setToolTip(self.tr("Dejar de crear el formulario"))
        self.done_button.clicked.connect(self.done_wanted)
        for button in (self.try_button, self.help_button, self.done_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            layout.addWidget(button)
        self.show_picked(None)
        self.hide()

    def sizeHint(self):  # noqa: N802 (Qt naming)
        hint = super().sizeHint()
        content = self.scroll.widget().sizeHint()
        bar = self.scroll.horizontalScrollBar().sizeHint().height()
        hint.setHeight(content.height() + (bar if self.width() < content.width() else 0))
        return hint

    def minimumSizeHint(self):  # noqa: N802
        hint = self.sizeHint()
        hint.setWidth(80)
        return hint

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.updateGeometry()  # the slider below comes and goes

    def show_kind(self, kind: str) -> None:
        button = self.kind_buttons.get(kind)
        if button is not None and not button.isChecked():
            button.setChecked(True)

    def show_picked(self, field) -> None:
        """What can be done with the picked field (None: nothing picked)."""
        self.change_button.setEnabled(field is not None and field.editable)
        self.remove_button.setEnabled(field is not None and not field.locked)

    def show_finding(self, done: int, total: int) -> None:
        if done >= total:
            self.progress.clear()
            self.find_button.setEnabled(True)
        else:
            self.progress.setText(
                self.tr("Buscando huecos: página {done} de {total}…").format(
                    done=done + 1, total=total
                )
            )
            self.find_button.setEnabled(False)
