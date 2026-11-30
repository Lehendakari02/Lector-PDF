"""«Rellenar en serie»: which column of the table goes to each place of the
document, where the copies go and how they are named."""

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core import series
from app.core.series import FIELD, Plan, Table, Template

LEAVE = -1  # a field nobody chose a column for: it stays as it is


class SeriesDialog(QDialog):
    """After ``exec()`` returns ``Accepted``: ``plan()``. ``remembered`` is
    what was chosen last time (``remembered_choice()`` gives it back)."""

    def __init__(
        self,
        parent: QWidget | None,
        template: Template,
        table: Table,
        stem: str,
        folder: Path,
        remembered: dict | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Rellenar en serie"))
        self.setMinimumWidth(640)
        self.template = template
        self.table = table
        remembered = remembered if isinstance(remembered, dict) else {}
        guessed = series.guess(template, table)

        intro = QLabel(
            self.tr(
                "Tabla «{0}»: {1} filas. Se crea un PDF por fila, con los datos de esa fila; "
                "el documento no cambia. Elige qué columna va en cada sitio."
            ).format(table.name, len(table.rows))
        )
        intro.setWordWrap(True)

        self.places = QTableWidget(len(template.places), 3)
        self.places.setHorizontalHeaderLabels(
            [self.tr("En el documento"), self.tr("Columna de la tabla"), self.tr("Fila 1")]
        )
        self.places.verticalHeader().setVisible(False)
        self.places.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.places.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        header = self.places.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self.choosers: list[QComboBox] = []
        for row, place in enumerate(template.places):
            name = QTableWidgetItem(place.shown_name)
            name.setToolTip(
                self.tr("Campo «{0}» (página {1})").format(place.name, place.page + 1)
                if place.kind == FIELD
                else self.tr("Marca en el texto: se cambia por el valor de la columna")
            )
            self.places.setItem(row, 0, name)
            chooser = QComboBox()
            chooser.setAccessibleName(self.tr("Columna para {0}").format(place.shown_name))
            chooser.addItem(
                self.tr("(dejarlo como está)") if place.kind == FIELD else self.tr("(vacío)"),
                LEAVE,
            )
            for index, column in enumerate(table.columns):
                chooser.addItem(column, index)
            chosen = guessed.get(place.id)
            if chosen is not None:
                chooser.setCurrentIndex(chosen + 1)
            chooser.currentIndexChanged.connect(lambda _i, r=row: self._show_example(r))
            self.places.setCellWidget(row, 1, chooser)
            self.places.setItem(row, 2, QTableWidgetItem(""))
            self.choosers.append(chooser)
            self._show_example(row)
        self.places.setMinimumHeight(min(360, 60 + 32 * len(template.places)))

        self.unmatched = QLabel()
        self.unmatched.setWordWrap(True)
        self._say_unmatched(guessed)

        self.stem = QLineEdit(stem)
        self.stem.setAccessibleName(self.tr("Principio del nombre de cada archivo"))
        self.name_column = QComboBox()
        self.name_column.setAccessibleName(self.tr("Columna que da nombre a cada archivo"))
        for index, column in enumerate(table.columns):
            self.name_column.addItem(column, index)
        self.name_column.setCurrentIndex(series.name_column(table))
        self.example_name = QLabel()
        self.stem.textChanged.connect(self._show_name)
        self.name_column.currentIndexChanged.connect(self._show_name)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel(self.tr("Nombre de cada archivo:")))
        name_row.addWidget(self.stem, 1)
        name_row.addWidget(QLabel(" - "))
        name_row.addWidget(self.name_column)

        self.folder = QLineEdit(str(folder))
        self.folder.setAccessibleName(self.tr("Carpeta donde se guardan"))
        change = QPushButton(self.tr("Cambiar…"))
        change.clicked.connect(self._choose_folder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(QLabel(self.tr("Carpeta:")))
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(change)

        self.flatten = QCheckBox(self.tr("&Fijar lo rellenado: ya no se podrá cambiar"))
        self.flatten.setChecked(remembered.get("fijar") is True)
        self.flatten.setToolTip(
            self.tr(
                "Lo escrito pasa a ser parte de la página: se ve igual en cualquier programa "
                "y nadie lo cambia sin querer."
            )
        )
        self.together = QCheckBox(self.tr("Además, &un PDF con todos juntos (para imprimir)"))
        self.together.setChecked(remembered.get("juntos") is True)

        warnings = []
        if template.signed:
            warnings.append(
                self.tr(
                    "Este documento está firmado con certificado: en las copias las firmas ya "
                    "no serán válidas. Firma después cada copia (con «Firmar varios "
                    "documentos», de una vez)."
                )
            )
        if template.xfa == "hybrid":
            warnings.append(
                self.tr(
                    "Es un formulario de Adobe (XFA): en las copias, también Adobe mostrará "
                    "lo que se ve aquí."
                )
            )
        self.warning = QLabel("\n\n".join(warnings))
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet("color: palette(link);")
        self.warning.setVisible(bool(warnings))

        buttons = QDialogButtonBox()
        self.go = buttons.addButton(
            self.tr("Crear {0} PDF").format(len(table.rows)),
            QDialogButtonBox.ButtonRole.AcceptRole,
        )
        self.go.setDefault(True)
        buttons.addButton(self.tr("Cancelar"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.places, 1)
        layout.addWidget(self.unmatched)
        layout.addLayout(name_row)
        layout.addWidget(self.example_name)
        layout.addLayout(folder_row)
        layout.addWidget(self.flatten)
        layout.addWidget(self.together)
        layout.addWidget(self.warning)
        layout.addWidget(buttons)
        self._show_name()

    # ---- what is shown ------------------------------------------------------

    def _show_example(self, row: int) -> None:
        column = self.choosers[row].currentData()
        value = ""
        if column is not None and column >= 0 and self.table.rows:
            value = self.table.rows[0][column]
        item = self.places.item(row, 2)
        if item is not None:
            item.setText(value)

    def _say_unmatched(self, guessed: dict) -> None:
        missing = [place for place in self.template.places if place.id not in guessed]
        if not missing:
            self.unmatched.setText(
                self.tr("Cada sitio tiene ya su columna. Revísalo y pulsa «Crear».")
            )
            return
        self.unmatched.setText(
            self.tr(
                "{0} sitios no tienen una columna con su nombre: elígela tú. Los que "
                "dejes así no se tocan."
            ).format(len(missing))
        )

    def _show_name(self) -> None:
        names = series.file_names(self.table, self._plan(rows=(0,)))
        self.example_name.setText(self.tr("Por ejemplo: «{0}»").format(names[0] if names else ""))

    def _choose_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, self.tr("Carpeta para los PDF rellenos"), self.folder.text()
        )
        if chosen:
            self.folder.setText(chosen)

    # ---- the answer ---------------------------------------------------------------

    def _plan(self, rows: tuple[int, ...] | None = None) -> Plan:
        return Plan(
            places=self.template.places,
            columns=tuple(int(chooser.currentData()) for chooser in self.choosers),
            folder=self.folder.text().strip(),
            stem=series.safe_name(self.stem.text()),
            name_column=int(self.name_column.currentData() or 0),
            flatten=self.flatten.isChecked(),
            together=self.together.isChecked(),
            rows=rows,
        )

    def plan(self) -> Plan:
        return self._plan()

    def choose(self, place_name: str, column: str | None) -> None:
        """Choose a column for a place (by its name), as a click would."""
        for chooser, place in zip(self.choosers, self.template.places, strict=True):
            if place.name == place_name:
                index = LEAVE if column is None else self.table.column(column)
                chooser.setCurrentIndex(0 if index in (None, LEAVE) else index + 1)

    def remembered_choice(self) -> dict:
        return {"fijar": self.flatten.isChecked(), "juntos": self.together.isChecked()}
