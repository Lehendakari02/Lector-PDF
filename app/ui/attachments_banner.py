"""The strip over a PDF that carries files inside (an e-invoice with its XML).

Adobe Reader shows a paperclip; here a strip says it in words, names the
files and opens their list. It never interrupts: it stays above the pages
until it is closed. It can be turned off in Ajustes.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

MAX_NAMES = 3  # the files named in the strip; the rest are counted


class AttachmentsBanner(QFrame):
    """Says which files the PDF carries and offers to see them."""

    show_wanted = Signal()  # open the list of attached files

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ocrBanner")  # the same look as the other strips
        self.setAccessibleName(self.tr("Aviso: archivos adjuntos"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 6, 10, 6)
        layout.setSpacing(8)
        self.message = QLabel()
        self.message.setObjectName("bannerMessage")
        self.message.setWordWrap(True)
        layout.addWidget(self.message, 1)
        self.show_button = QPushButton(self.tr("Ver adjuntos"))
        self.show_button.setObjectName("bannerMainButton")
        self.show_button.setToolTip(self.tr("Abrir, guardar o añadir los archivos de este PDF"))
        self.show_button.clicked.connect(self.show_wanted)
        self.close_button = QPushButton(self.tr("Entendido"))
        self.close_button.setToolTip(self.tr("Quita este aviso"))
        self.close_button.clicked.connect(self.hide)
        for button in (self.show_button, self.close_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            layout.addWidget(button)
        self.hide()

    def offer(self, names) -> None:
        """Say that the PDF carries the files called ``names``."""
        names = [name for name in names if name]
        if not names:
            self.hide()
            return
        shown = ", ".join(f"«{name}»" for name in names[:MAX_NAMES])
        if len(names) > MAX_NAMES:
            shown += " " + self.tr("y {0} más").format(len(names) - MAX_NAMES)
        if len(names) == 1:
            text = self.tr("Este PDF lleva un archivo adjunto: {0}.").format(shown)
        else:
            text = self.tr("Este PDF lleva {0} archivos adjuntos: {1}.").format(len(names), shown)
        self.message.setText(text)
        self.show()
