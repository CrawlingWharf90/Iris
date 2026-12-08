"""Small edit window used by `iris -e prompt|theme` when no new value is given."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QVBoxLayout

from . import neu
from .neu import NeuButton, NeuCard, NeuLineEdit, NeuTextEdit, hbox, ui_font


class EditDialog(QDialog):
    def __init__(self, field: str, current: str) -> None:
        super().__init__()
        self.setWindowTitle(f"Iris - edit {field}")
        self.setWindowIcon(QIcon(neu.app_icon_pixmap(64)))
        self.setObjectName("Root")
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        card = NeuCard(radius=24, padding=20)
        root.addWidget(card)
        from PySide6.QtWidgets import QLabel
        title = QLabel(f"EDIT {field.upper()}")
        title.setObjectName("Section")
        title.setFont(ui_font(10, neu.QFont.Weight.DemiBold))
        card.body.addWidget(title)
        if field == "prompt":
            self.editor = NeuTextEdit("Describe what the video is about")
            self.editor.setMinimumHeight(150)
        else:
            self.editor = NeuLineEdit("General theme, e.g. finance")
            self.editor.returnPressed.connect(self.accept)
        self.editor.setText(current)
        card.body.addWidget(self.editor, 1)
        cancel = NeuButton("Cancel", min_width=110)
        cancel.clicked.connect(self.reject)
        confirm = NeuButton("Confirm", primary=True, min_width=130)
        confirm.clicked.connect(self.accept)
        card.body.addLayout(hbox(None, cancel, confirm))
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.accept)
        self.resize(560, 340 if field == "prompt" else 240)
        self.editor.edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def value(self) -> str:
        return self.editor.text().strip()


def edit_value(field: str, current: str) -> str | None:
    """Show the dialog; return the new text, or None if cancelled."""
    try:
        from .app import make_app
    except ImportError:  # no GUI toolkit: fall back to the terminal editor
        from .. import keyinput
        value = keyinput.read_text(f"Edit {field}", current)
        return None if value is keyinput.CANCEL else value
    make_app()
    dialog = EditDialog(field, current)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    return dialog.value() if accepted else None
