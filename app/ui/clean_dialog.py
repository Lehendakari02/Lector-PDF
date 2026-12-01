"""«Copia sin anotaciones»: what the clean copy leaves out."""

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget

from app.core.clean_copy import Findings, Options


class CleanDialog(QDialog):
    """After ``exec()`` returns ``Accepted``: ``options``. ``remembered`` is
    what was chosen last time (``remembered_choice()`` gives it back)."""

    def __init__(
        self, parent: QWidget | None, findings: Findings, remembered: dict | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Copia sin anotaciones"))
        self.findings = findings
        remembered = remembered if isinstance(remembered, dict) else {}
        intro = QLabel(
            self.tr(
                "Se guarda una copia aparte, para pasarla a otra persona. Tu documento no "
                "cambia: sigues teniendo todo lo tuyo."
            )
        )
        intro.setWordWrap(True)

        own = findings.own + findings.bookmarks
        self.own = QLabel(
            self.tr("Se quitan tus subrayados, notas, textos y dibujos ({0}).").format(own)
        )
        self.own.setWordWrap(True)
        self.own.setVisible(own > 0)
        if findings.bookmarks:
            self.own.setText(
                self.tr(
                    "Se quitan tus subrayados, notas, textos, dibujos y marcadores ({0})."
                ).format(own)
            )

        self.additions = QCheckBox(
            self.tr("Quitar también los &márgenes y hojas que añadiste ({0})").format(
                findings.margins + findings.sheets
            )
        )
        self.additions.setToolTip(
            self.tr("Las páginas vuelven a su tamaño y se quitan las hojas en blanco añadidas.")
        )
        self.additions.setChecked(remembered.get("margenes", True) is not False)
        self.additions.setVisible(findings.margins + findings.sheets > 0)

        self.pictures = QCheckBox(
            self.tr("Quitar también tus &firmas a mano y sellos ({0})").format(findings.pictures)
        )
        self.pictures.setChecked(remembered.get("firmas", False) is True)
        self.pictures.setVisible(findings.pictures > 0)

        self.theirs = QCheckBox(
            self.tr("Quitar también las anotaciones que ya &traía ({0})").format(findings.theirs)
        )
        self.theirs.setToolTip(
            self.tr(
                "Notas y marcas hechas con otros programas (Adobe, Edge…) o por otras personas."
            )
        )
        self.theirs.setChecked(remembered.get("ajenas", False) is True)
        self.theirs.setVisible(findings.theirs > 0)

        kept = QLabel(
            self.tr(
                "Los campos de formulario y lo escrito en ellos, el índice y los enlaces "
                "propios del documento se quedan siempre."
            )
        )
        kept.setWordWrap(True)
        self.warning = QLabel(
            self.tr(
                "Está firmado con certificado: en la copia esa firma ya no valdrá, porque es "
                "otro archivo."
            )
        )
        self.warning.setWordWrap(True)
        self.warning.setVisible(findings.signed)
        self.nothing = QLabel(
            self.tr("No tiene anotaciones tuyas: la copia saldrá igual que el documento.")
        )
        self.nothing.setWordWrap(True)
        self.nothing.setVisible(not findings.anything)

        buttons = QDialogButtonBox()
        go = buttons.addButton(self.tr("Guardar la copia"), QDialogButtonBox.ButtonRole.AcceptRole)
        go.setDefault(True)
        buttons.addButton(self.tr("Cancelar"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        for widget in (
            intro,
            self.own,
            self.additions,
            self.pictures,
            self.theirs,
            kept,
            self.warning,
            self.nothing,
        ):
            layout.addWidget(widget)
        layout.addWidget(buttons)

    @property
    def options(self) -> Options:
        findings = self.findings
        return Options(
            theirs=findings.theirs > 0 and self.theirs.isChecked(),
            pictures=findings.pictures > 0 and self.pictures.isChecked(),
            additions=self.additions.isChecked(),
        )

    def remembered_choice(self) -> dict:
        return {
            "margenes": self.additions.isChecked(),
            "firmas": self.pictures.isChecked(),
            "ajenas": self.theirs.isChecked(),
        }
