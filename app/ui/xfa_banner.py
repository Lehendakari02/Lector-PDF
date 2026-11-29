"""The strip over a form made for Adobe Reader (an XFA form of Adobe LiveCycle).

Such a form looks empty here, or says only "Please wait...", and the program
cannot fill it (see ``app.core.xfa``). The strip says so at once, instead of
leaving the user wondering, and offers to open the form in Adobe Reader when
it is on the computer. It never interrupts: it stays above the pages until
it is closed.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from app.core.xfa import XfaKind


class XfaBanner(QFrame):
    """Says that the form is for Adobe Reader and offers to open it there."""

    adobe_wanted = Signal()  # open it in Adobe Reader
    help_wanted = Signal()  # what this means and what to do

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ocrBanner")  # the same look as the other strips
        self.setAccessibleName(self.tr("Aviso: formulario de Adobe"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 6, 10, 6)
        layout.setSpacing(8)
        self.message = QLabel()
        self.message.setObjectName("bannerMessage")
        self.message.setWordWrap(True)
        layout.addWidget(self.message, 1)
        self.adobe_button = QPushButton(self.tr("Abrir en Adobe Reader"))
        self.adobe_button.setObjectName("bannerMainButton")
        self.adobe_button.setToolTip(
            self.tr("Abre este formulario en Adobe Acrobat Reader, que sí sabe rellenarlo")
        )
        self.adobe_button.clicked.connect(self.adobe_wanted)
        self.help_button = QPushButton(self.tr("Qué hago"))
        self.help_button.setToolTip(self.tr("Explica qué formularios son estos y cómo rellenarlos"))
        self.help_button.clicked.connect(self.help_wanted)
        self.close_button = QPushButton(self.tr("Entendido"))
        self.close_button.setToolTip(self.tr("Quita este aviso"))
        self.close_button.clicked.connect(self.hide)
        for button in (self.adobe_button, self.help_button, self.close_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            layout.addWidget(button)
        self.kind: XfaKind | None = None
        self.hide()

    def offer(self, kind: XfaKind, adobe_found: bool) -> None:
        """Show the warning for a form of this ``kind``. «Abrir en Adobe
        Reader» is only offered with Adobe Reader on the computer."""
        self.kind = kind
        if kind is XfaKind.DYNAMIC:
            text = self.tr(
                "Este formulario solo se puede rellenar en Adobe Reader: está hecho con "
                "Adobe LiveCycle (formulario XFA), y fuera de Adobe se ve vacío o con "
                "«Please wait…»."
            )
        else:
            text = self.tr(
                "Este formulario está hecho para Adobe Reader (formulario XFA). Puedes "
                "rellenarlo aquí, pero en Adobe Reader, y para quien lo reciba, puede salir "
                "vacío. Si vas a enviarlo, rellénalo en Adobe Reader."
            )
        if not adobe_found:
            text += " " + self.tr("Adobe Acrobat Reader es gratuito.")
        self.message.setText(text)
        self.adobe_button.setVisible(adobe_found)
        self.show()

    def withdraw(self) -> None:
        self.kind = None
        self.hide()
