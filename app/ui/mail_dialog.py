"""«Enviar por correo»: which mail to write with (task R.10)."""

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from app.core import mail


def choice_names(program: str | None) -> dict[str, str]:
    """The visible name of each way of sending, as the settings show them."""

    def tr(text: str) -> str:
        return QCoreApplication.translate("MailDialog", text)

    program_name = (
        tr("Mi programa de correo ({0})").format(program)
        if program
        else tr("Mi programa de correo (Outlook, Thunderbird…)")
    )
    return {
        mail.PROGRAM: program_name,
        mail.GMAIL: tr("Gmail, en el navegador"),
        mail.OUTLOOK_COM: tr("Outlook.com o Hotmail, en el navegador"),
        mail.MICROSOFT_365: tr("Outlook del trabajo o de clase (Microsoft 365), en el navegador"),
        mail.YAHOO: tr("Yahoo Mail, en el navegador"),
        mail.OTHER: tr("Otro (el que abre los enlaces de correo)"),
    }


class MailChoiceDialog(QDialog):
    """Asks how to send. After ``exec()`` returns ``Accepted``: ``chosen``
    (one of ``mail.CHOICES``) and ``remember``.

    ``program`` is the mail program of Windows (None if there is none: then
    it is not offered). ``reason`` says why it asks, when it is not the first
    time (the program did not answer)."""

    def __init__(
        self,
        parent: QWidget | None,
        program: str | None,
        current: str | None = None,
        reason: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Enviar por correo"))
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        self.reason = QLabel(reason)
        self.reason.setWordWrap(True)
        self.reason.setVisible(bool(reason))
        layout.addWidget(self.reason)

        question = QLabel(self.tr("¿Con qué correo escribes?"))
        question.setObjectName("settingsHeading")
        layout.addWidget(question)

        self.group = QButtonGroup(self)
        self.buttons: dict[str, QRadioButton] = {}
        names = choice_names(program)
        offered = mail.CHOICES if program else mail.WEB_CHOICES
        for how in offered:
            button = QRadioButton(names[how])
            self.group.addButton(button)
            self.buttons[how] = button
            layout.addWidget(button)
        start = current if current in self.buttons else offered[0]
        self.buttons[start].setChecked(True)

        self.note = QLabel(
            self.tr(
                "Con tu programa de correo, el PDF va ya adjunto en un correo nuevo. "
                "Con un correo en el navegador, se abre un correo nuevo y la carpeta con "
                "el PDF marcado: arrástralo al correo."
            )
            if program
            else self.tr(
                "Se abre un correo nuevo en el navegador y la carpeta con el PDF marcado: "
                "arrástralo al correo. (No hay un programa de correo como Outlook o "
                "Thunderbird que pueda adjuntarlo solo.)"
            )
        )
        self.note.setObjectName("dialogNote")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)

        self.remember_box = QCheckBox(self.tr("&Recordarlo (se cambia en Ajustes → General)"))
        self.remember_box.setChecked(True)
        layout.addWidget(self.remember_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = buttons.addButton(
            self.tr("&Escribir el correo"), QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.go.setDefault(True)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Cancelar"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def chosen(self) -> str:
        return next(how for how, button in self.buttons.items() if button.isChecked())

    def choose(self, how: str) -> None:
        self.buttons[how].setChecked(True)

    @property
    def remember(self) -> bool:
        return self.remember_box.isChecked()
