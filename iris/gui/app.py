"""Iris GUI (PySide6, neumorphic)."""
from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QRectF, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QFileDialog, QLabel, QMainWindow,
                               QMessageBox, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from ..config import RESOLUTION_PRESETS, STYLES, Settings, State
from ..themes import THEMES
from ..generator import Thumbnail, default_zip_name, export_zip, generate, unique_path
from ..progress import Cancelled, ProgressHub, TaskInfo, format_eta
from . import neu
from .neu import (NeuButton, NeuCard, NeuLineEdit, NeuProgress, NeuTextEdit, Segmented,
                  ThumbCard, hbox, ui_font)

MODE_KEYS = ["default", "video", "shorts"]
MODE_LABELS = ["Both", "Video", "Shorts"]
TASK_LABELS = {"fetch": "Video data", "snapshots": "Snapshots", "prompt": "Prompt", "theme": "Theme", "thumbs": "Thumbnails"}


def label(text: str, name: str = "", font: QFont | None = None) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    if font:
        lab.setFont(font)
    return lab


# ====================================================================== worker
class Worker(QThread):
    progress = Signal(object)        # dict snapshot of a TaskInfo
    analyzed = Signal(object)        # AutoResult, emitted mid-job in auto mode
    done = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, job: Callable[["Worker", ProgressHub], object]) -> None:
        super().__init__()
        self.job = job
        self.hub = ProgressHub(self._relay)

    def _relay(self, info: TaskInfo) -> None:
        self.progress.emit({
            "key": info.key, "label": info.label, "fraction": info.fraction, "status": info.status,
            "eta": info.eta, "finished": info.finished, "elapsed": info.elapsed, "completed": info.completed,
        })

    def run(self) -> None:
        try:
            self.done.emit(self.job(self, self.hub))
        except Cancelled:
            self.cancelled.emit()
        except Exception as exc:
            traceback.print_exc()
            self.failed.emit(str(exc) or exc.__class__.__name__)


# ====================================================================== preview
class PreviewWindow(QWidget):
    """Full-screen viewer. ←/→ browse, Space toggles selection, Esc/click closes."""

    toggled = Signal(int)

    def __init__(self, thumbs: list[Thumbnail], index: int, selected: set[int]) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.thumbs, self.index, self.selected = thumbs, index, selected
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pix: dict[int, QPixmap] = {}

    def pix(self) -> QPixmap:
        if self.index not in self._pix:
            self._pix[self.index] = QPixmap(self.thumbs[self.index].path)
        return self._pix[self.index]

    def keyPressEvent(self, e):
        key = e.key()
        if key in (Qt.Key.Key_Escape, Qt.Key.Key_Q):
            self.close()
        elif key in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self.index = (self.index + 1) % len(self.thumbs)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.index = (self.index - 1) % len(self.thumbs)
        elif key == Qt.Key.Key_Space:
            self.toggled.emit(self.index)
        self.update()

    def mouseReleaseEvent(self, e):
        self.close()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(18, 20, 28))
        pm = self.pix()
        area = QRectF(self.rect()).adjusted(40, 40, -40, -90)
        scaled = pm.size().scaled(area.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRectF(0, 0, scaled.width(), scaled.height())
        target.moveCenter(area.center())
        p.drawPixmap(target.toRect(), pm)
        t = self.thumbs[self.index]
        kind = "Video" if t.kind == "video" else "Shorts"
        mark = "  ·  ✓ selected" if self.index in self.selected else ""
        p.setPen(QColor(220, 224, 235))
        p.setFont(ui_font(11, QFont.Weight.DemiBold))
        p.drawText(QRectF(0, self.height() - 80, self.width(), 30), Qt.AlignmentFlag.AlignCenter,
                   f"{kind} {t.index}/{sum(1 for x in self.thumbs if x.kind == t.kind)}   ·   "
                   f"{pm.width()}×{pm.height()}{mark}")
        p.setPen(QColor(140, 148, 168))
        p.setFont(ui_font(9.5))
        p.drawText(QRectF(0, self.height() - 50, self.width(), 24), Qt.AlignmentFlag.AlignCenter,
                   "← → browse    Space select    Esc / click close")


# ====================================================================== results
class ResultsPage(QWidget):
    back = Signal()

    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.window_ = window
        self.thumbs: list[Thumbnail] = []
        self.cards: list[ThumbCard] = []
        self.selected: set[int] = set()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 22)
        outer.setSpacing(8)
        self.count_label = label("", "Muted", ui_font(10))
        self.select_btn = NeuButton("Select all", min_width=110)
        self.select_btn.clicked.connect(self.toggle_all)
        outer.addLayout(hbox(label("RESULTS", "Title", ui_font(16, QFont.Weight.Bold)), None,
                             self.count_label, self.select_btn))

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = QWidget()
        self.grid = QVBoxLayout(self.content)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(6)
        self.scroll.setWidget(self.content)
        outer.addWidget(self.scroll, 1)

        self.back_btn = NeuButton("Back", icon_text="←", min_width=110)
        self.back_btn.clicked.connect(self.back)
        self.download_btn = NeuButton("Download all", primary=True, icon_text="⤓", min_width=200)
        self.download_btn.clicked.connect(self.download)
        self.toast = label("", "Muted", ui_font(9.5))
        self.toast.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.toast.setOpenExternalLinks(False)
        self.toast.linkActivated.connect(lambda url: QDesktopServices.openUrl(QUrl.fromLocalFile(url)))
        outer.addLayout(hbox(self.back_btn, None, self.toast, self.download_btn))
        QShortcut(QKeySequence("Ctrl+A"), self, activated=self.toggle_all)

    # ---------------------------------------------------------------- data
    def show_results(self, thumbs: list[Thumbnail], prompt: str, theme: str) -> None:
        self.thumbs, self.prompt, self.theme = thumbs, prompt, theme
        self.selected.clear()
        self.toast.setText("")
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                _clear_layout(item.layout())
        self.cards = []
        self.rows: dict[str, list[ThumbCard]] = {"short": [], "video": []}
        for i, t in enumerate(thumbs):
            card = ThumbCard(t)
            card.index = i
            card.clicked.connect(lambda c: self.toggle(c.index))
            card.doubleClicked.connect(lambda c: self.preview(c.index))
            self.cards.append(card)
            self.rows[t.kind].append(card)
        for kind, title in (("short", "SHORTS"), ("video", "VIDEO")):
            cards = self.rows[kind]
            if not cards:
                continue
            self.grid.addSpacing(6)
            self.grid.addWidget(label(f"{title}  ·  {len(cards)}", "Section", ui_font(9.5, QFont.Weight.DemiBold)))
            per_row = self._per_row(kind, len(cards))
            for start in range(0, len(cards), per_row):
                self.grid.addLayout(hbox(None, *cards[start:start + per_row], None, spacing=4))
        self.grid.addStretch(1)
        self.relayout()
        self.update_labels()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.relayout()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.relayout)

    @staticmethod
    def _per_row(kind: str, n: int) -> int:
        if kind == "short":
            return 5
        return 3 if n <= 6 else 4

    def relayout(self) -> None:
        """Size the cards so all rows fit the window without scrolling when possible."""
        if not self.cards:
            return
        avail_w = self.scroll.width() - 14
        avail_h = self.scroll.height() - 40 * sum(1 for k in self.rows if self.rows[k])   # section labels
        m2 = 2 * self.cards[0].m
        gap = 4
        widths, aspects, rows = {}, {}, {}
        for kind, cap in (("short", 300), ("video", 420)):
            cards = self.rows[kind]
            if not cards:
                continue
            per_row = self._per_row(kind, len(cards))
            size = cards[0].pixmap.size()
            aspects[kind] = size.width() / max(1, size.height()) if not size.isEmpty() else (9 / 16 if kind == "short" else 16 / 9)
            rows[kind] = -(-len(cards) // per_row)
            widths[kind] = min((avail_w - (per_row - 1) * gap) / per_row - m2, cap)
        needed = sum(rows[k] * (widths[k] / aspects[k] + m2) for k in widths)
        if needed > avail_h > 0:
            fixed = sum(rows[k] * m2 for k in widths)
            factor = max(0.45, (avail_h - fixed) / max(1, needed - fixed))
            widths = {k: w * factor for k, w in widths.items()}
        for kind, w in widths.items():
            for c in self.rows[kind]:
                c.set_body_size(int(w), int(w / aspects[kind]))

    # ---------------------------------------------------------------- selection
    def toggle(self, index: int) -> None:
        self.selected ^= {index}
        self.cards[index].selected = index in self.selected
        self.cards[index].update()
        self.update_labels()

    def toggle_all(self) -> None:
        everything = set(range(len(self.cards)))
        self.selected = set() if self.selected == everything else everything
        for i, c in enumerate(self.cards):
            c.selected = i in self.selected
            c.update()
        self.update_labels()

    def update_labels(self) -> None:
        n = len(self.selected)
        total = len(self.thumbs)
        self.count_label.setText(f"{n} of {total} selected" if n else f"{total} thumbnails · click to select")
        self.download_btn.setText(f"Download selected ({n})" if n else f"Download all ({total})")
        self.select_btn.setText("Select none" if n == total and total else "Select all")
        self.download_btn.updateGeometry()

    def preview(self, index: int) -> None:
        self.viewer = PreviewWindow(self.thumbs, index, self.selected)
        self.viewer.toggled.connect(self.toggle)
        self.viewer.showFullScreen()

    # ---------------------------------------------------------------- download
    def download(self) -> None:
        chosen = [self.thumbs[i] for i in sorted(self.selected)] or self.thumbs
        settings = self.window_.settings
        out_dir = Path(settings.get("general", "output_dir")).expanduser()
        suggestion = unique_path(out_dir / default_zip_name(self.prompt))
        path, _ = QFileDialog.getSaveFileName(self, "Save thumbnails", str(suggestion), "Zip archive (*.zip)")
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        try:
            dest = export_zip(chosen, Path(path), self.prompt, self.theme)
        except OSError as exc:
            QMessageBox.warning(self, "Iris", f"Could not save the zip:\n{exc}")
            return
        settings.set("general", "output_dir", str(dest.parent))
        state = self.window_.state
        state.last_zip = str(dest)
        state.save()
        self.toast.setText(f'Saved {len(chosen)} to <a href="{dest.parent}" style="color:{neu.T.accent}">{dest.name}</a>')


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().setParent(None)
        elif item.layout():
            _clear_layout(item.layout())


# ====================================================================== input page
class InputPage(QWidget):
    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.window_ = window
        s, st = window.settings, window.state

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 22)
        outer.setSpacing(10)

        # header: logo + title | Mode Toggle | settings
        logo = QLabel()
        logo.setPixmap(neu.app_icon_pixmap(40))
        self.toggle = Segmented(["Manual", "Auto"], current=1 if s.get("gui", "input_mode") == "auto" else 0)
        self.toggle.changed.connect(self.on_toggle)
        self.settings_btn = NeuButton("", icon_text="⚙", radius=14)
        self.settings_btn.setToolTip("Settings")
        self.settings_btn.clicked.connect(window.open_settings)
        self.theme_btn = NeuButton("", icon_text="◐", radius=14)
        self.theme_btn.setToolTip("Switch theme")
        self.theme_btn.clicked.connect(window.cycle_theme)
        title = label("IRIS", "Title", ui_font(17, QFont.Weight.Bold))
        left = QWidget()
        left.setLayout(hbox(logo, title, None, spacing=10))
        left.setFixedWidth(self.settings_btn.sizeHint().width() * 2 + 60)
        right = QWidget()
        right.setLayout(hbox(None, self.theme_btn, self.settings_btn, spacing=0))
        right.setFixedWidth(left.width())
        outer.addLayout(hbox(left, None, self.toggle, None, right))

        # main card with the two forms
        self.card = NeuCard(radius=26, padding=22)
        self.forms = QStackedWidget()
        self.card.body.addWidget(self.forms)
        outer.addWidget(self.card, 1)

        manual = QWidget()
        ml = QVBoxLayout(manual)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(8)
        self.prompt_edit = NeuTextEdit("What is the video about?  e.g. \"I tried every budget app for 30 days\"")
        self.theme_edit = NeuLineEdit("General theme, e.g. finance")
        self.prompt_edit.setText(st.prompt)
        self.theme_edit.setText(st.theme)
        self.mic_buttons: list[neu.MicButton] = []
        self._dictating = None                 # (button, editor) while recording / transcribing
        self._mic_timer = QTimer(self)
        self._mic_timer.timeout.connect(self._tick_dictation)
        self.mic_btn = self._mic_for(self.prompt_edit)
        ml.addLayout(hbox(label("PROMPT", "Section"), None, self.mic_btn))
        ml.addWidget(self.prompt_edit, 1)
        ml.addSpacing(6)
        ml.addWidget(label("THEME", "Section"))
        ml.addWidget(self.theme_edit)
        self.forms.addWidget(manual)

        auto = QWidget()
        al = QVBoxLayout(auto)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(8)
        self.link_edit = NeuLineEdit("Paste a YouTube link (videos up to 10 h)")
        self.link_edit.setText(st.link)
        self.analyze_btn = NeuButton("Analyze", icon_text="⟳", min_width=120)
        self.analyze_btn.setToolTip("Fill the prompt and theme from the video without generating yet")
        self.analyze_btn.clicked.connect(lambda: window.start(analyze_only=True))
        self.link_edit.returnPressed.connect(lambda: window.start(analyze_only=True))
        al.addWidget(label("YOUTUBE LINK", "Section"))
        row = hbox(self.link_edit, self.analyze_btn, spacing=6)
        al.addLayout(row)
        al.addSpacing(6)
        self.auto_prompt = NeuTextEdit("The generated prompt appears here. You can edit it.")
        self.auto_theme = NeuLineEdit("The generated theme appears here")
        self.auto_prompt.setText(st.auto_prompt)
        self.auto_theme.setText(st.auto_theme)
        self.auto_mic_btn = self._mic_for(self.auto_prompt)
        al.addLayout(hbox(label("PROMPT  ·  EDITABLE PREVIEW", "Section"), None, self.auto_mic_btn))
        al.addWidget(self.auto_prompt, 1)
        al.addSpacing(6)
        al.addWidget(label("THEME  ·  EDITABLE PREVIEW", "Section"))
        al.addWidget(self.auto_theme)
        self.forms.addWidget(auto)
        self.forms.setCurrentIndex(self.toggle.index())

        # progress card (hidden until a job runs)
        self.progress_card = NeuCard(radius=22, padding=18)
        self.progress_card.body.setSpacing(6)
        self.progress_rows: dict[str, NeuProgress] = {}
        self.progress_card.hide()
        outer.addWidget(self.progress_card)

        # bottom: format selector | status | Generate
        mode = s.get("general", "mode")
        self.format = Segmented(MODE_LABELS, current=MODE_KEYS.index(mode) if mode in MODE_KEYS else 0, width_per=92)
        self.refresh_format_tooltip()
        self.format.changed.connect(lambda i: s.set("general", "mode", MODE_KEYS[i]))
        self.status = label("", "Muted", ui_font(9.5))
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.generate_btn = NeuButton("Generate", primary=True, icon_text="✦", min_width=170)
        self.generate_btn.clicked.connect(lambda: window.start(analyze_only=False))
        outer.addLayout(hbox(self.format, 10, self.status, self.generate_btn))
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=lambda: window.start(analyze_only=False))
        self.apply_dictation_visibility()

    def _mic_for(self, editor: NeuTextEdit) -> "neu.MicButton":
        btn = neu.MicButton()
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)          # keep the caret in the prompt field
        btn.clicked.connect(lambda: self.toggle_dictation(btn, editor))
        self.mic_buttons.append(btn)
        return btn

    def refresh_format_tooltip(self) -> None:
        s = self.window_.settings
        self.format.setToolTip(f"Both = {s.count('video')} video + {s.count('shorts')} Shorts thumbnails "
                               f"(change the counts in Settings)")

    # ---------------------------------------------------------------- dictation
    def apply_dictation_visibility(self) -> None:
        """Dictate buttons only appear when the speech extras are installed and allowed."""
        from .. import speech
        show = speech.available() and bool(self.window_.settings.get("speech", "allow_dictation"))
        for btn in self.mic_buttons:
            if not show and btn.mode == "recording":
                self._stop_dictation(transcribe=False)
            btn.setVisible(show)

    def toggle_dictation(self, button: "neu.MicButton", editor: NeuTextEdit) -> None:
        from .. import speech
        if button.mode == "busy" or (self._dictating is not None and self._dictating[0] is not button):
            return                                 # one dictation at a time
        if button.mode == "recording":
            self._stop_dictation()
            return
        try:
            self.recorder = speech.Recorder()
            self.recorder.start()
        except speech.SpeechUnavailable as exc:
            self.window_.show_error(str(exc))
            return
        self._dictating = (button, editor)
        for other in self.mic_buttons:
            other.setEnabled(other is button)
        self.window_.clear_status()
        button.set_mode("recording", "Stop  0:00")
        self._mic_timer.start(80)

    def _tick_dictation(self) -> None:
        from ..speech import MAX_SECONDS
        button = self._dictating[0]
        sec = int(self.recorder.elapsed)
        button.level = self.recorder.level
        button.set_mode("recording", f"Stop  {sec // 60}:{sec % 60:02d}")
        if sec >= MAX_SECONDS:
            self._stop_dictation()

    def _stop_dictation(self, transcribe: bool = True) -> None:
        self._mic_timer.stop()
        button, editor = self._dictating
        audio = self.recorder.stop()

        def finish():
            button.set_mode("idle", "Dictate")
            for other in self.mic_buttons:
                other.setEnabled(True)
            self._dictating = None

        if not transcribe:
            finish()
            return
        button.set_mode("busy", "Transcribing…")
        settings = self.window_.settings
        model = settings.get("speech", "dictation_model")
        language = settings.get("speech", "dictation_language")

        def job(worker, hub):
            from ..speech import transcribe as run
            return run(audio, model, language, status=lambda msg: worker.progress.emit({"dictation": msg}))

        self._dictation = Worker(job)
        self._dictation.progress.connect(lambda d: self.status.setText(d.get("dictation", "")))
        self._dictation.done.connect(lambda text: self._insert_dictation(editor, text))
        self._dictation.failed.connect(self.window_.show_error)
        self._dictation.finished.connect(finish)
        self._dictation.start()

    def _insert_dictation(self, editor: NeuTextEdit, text: str) -> None:
        self.window_.clear_status()
        if not text:
            self.status.setText("Didn't catch anything. Try again a bit closer to the microphone.")
            return
        edit = editor.edit
        cursor = edit.textCursor()
        if not edit.hasFocus():           # not typing in the field: add to the end
            cursor.movePosition(cursor.MoveOperation.End)
        before = edit.toPlainText()[:cursor.position()]
        if before and not before[-1].isspace():
            text = " " + text
        cursor.insertText(text)
        edit.setTextCursor(cursor)
        edit.setFocus()

    def stop_recording_quietly(self) -> None:
        if self._dictating is not None and self._dictating[0].mode == "recording":
            self._stop_dictation(transcribe=False)

    def on_toggle(self, index: int) -> None:
        self.forms.setCurrentIndex(index)
        self.window_.settings.set("gui", "input_mode", "auto" if index else "manual")

    @property
    def is_auto(self) -> bool:
        return self.toggle.index() == 1

    def current_inputs(self) -> tuple[str, str]:
        if self.is_auto:
            return self.auto_prompt.text().strip(), self.auto_theme.text().strip()
        return self.prompt_edit.text().strip(), self.theme_edit.text().strip()

    # ---------------------------------------------------------------- busy state
    def set_busy(self, busy: bool) -> None:
        for w in (self.toggle, self.format, self.analyze_btn, self.settings_btn, self.theme_btn, self.forms):
            w.setEnabled(not busy)
        self.generate_btn.setText("Cancel" if busy else "Generate")
        self.generate_btn.icon_text = "✕" if busy else "✦"
        self.generate_btn.primary = not busy
        self.generate_btn.update()
        if busy:
            for row in self.progress_rows.values():
                row.deleteLater()
            self.progress_rows.clear()
            self.progress_card.show()

    def on_progress(self, d: dict) -> None:
        row = self.progress_rows.get(d["key"])
        if row is None:
            row = NeuProgress(TASK_LABELS.get(d["key"], d["label"]))
            self.progress_rows[d["key"]] = row
            self.progress_card.body.addWidget(row)
        if d["finished"]:
            eta = f"done in {format_eta(d['elapsed'])}"
        else:
            eta = f"ETA {format_eta(d['eta'])}"
        busy = not d["finished"] and d["fraction"] <= 0
        row.set_state(d["fraction"], d["status"], eta if not busy else "", busy)


# ====================================================================== settings dialog
class SettingsDialog(QWidget):
    """Settings window; every change is written to disk on Save."""

    saved = Signal()

    def __init__(self, settings: Settings, state: State | None = None, parent=None) -> None:
        # no title-bar close button: the window closes only with Save or Cancel
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.CustomizeWindowHint
                         | Qt.WindowType.WindowTitleHint)
        self.state = state
        self._may_close = False
        from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox
        from ..config import CHOICES
        from ..generator import BACKEND_INFO
        self.setWindowTitle("Iris settings")
        self.setObjectName("Root")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.settings = settings
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = self.scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setObjectName("Root")
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(14, 14, 14, 14)
        scroll.setWidget(holder)
        root.addWidget(scroll)
        card = NeuCard(radius=24, padding=20)
        hl.addWidget(card)
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        card.body.addLayout(form)
        self.fields: dict[tuple[str, str], Callable[[], object]] = {}

        def section(text):
            lab = label(text, "Section")
            lab.setContentsMargins(0, 10, 0, 2)
            form.addRow(lab)

        def add(text, field):
            lab = QLabel(text)
            lab.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lab.setMinimumHeight(max(30, field.sizeHint().height()))
            form.addRow(lab, field)

        def combo(sec, key, text, labels=None):
            cb = QComboBox()
            options = CHOICES[(sec, key)]
            for opt in options:
                cb.addItem(labels.get(opt, opt) if labels else opt, opt)
            cb.setCurrentIndex(max(0, options.index(settings.get(sec, key)) if settings.get(sec, key) in options else 0))
            cb.setMinimumHeight(36)
            add(text, cb)
            self.fields[(sec, key)] = lambda cb=cb: cb.currentData()

        def line(sec, key, text, placeholder="", browse=None):
            edit = NeuLineEdit(placeholder)
            edit.setMinimumWidth(260)
            edit.setText("" if settings.get(sec, key) is None else str(settings.get(sec, key)))
            if browse:
                btn = NeuButton("Browse", radius=12, compact=True)
                btn.clicked.connect(lambda: self._browse(edit, browse))
                w = QWidget()
                w.setLayout(hbox(edit, btn, spacing=2))
                add(text, w)
            else:
                add(text, edit)
            self.fields[(sec, key)] = lambda e=edit: e.text().strip() or None

        def switch(sec, key, text):
            sw = neu.NeuSwitch()
            sw.setChecked(bool(settings.get(sec, key)))
            add(text, sw)
            self.fields[(sec, key)] = lambda sw=sw: sw.isChecked()
            return sw

        def number(sec, key, text, lo, hi, special="default"):
            sb = QSpinBox()
            if special is None:                  # required value: no "default" entry
                sb.setRange(lo, hi)
                sb.setValue(int(settings.get(sec, key)))
            else:
                sb.setRange(lo - 1, hi)
                sb.setSpecialValueText(special)
                sb.setValue(settings.get(sec, key) if settings.get(sec, key) is not None else lo - 1)
            sb.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            sb.setMinimumHeight(36)
            add(text, sb)
            self.fields[(sec, key)] = lambda sb=sb, lo=lo: None if sb.value() < lo else sb.value()

        def slider(sec, key, text):
            sl = neu.NeuSlider(1, 10, settings.get(sec, key))
            value = QLabel(str(sl.value()))
            value.setFont(ui_font(11, QFont.Weight.Bold))
            value.setFixedWidth(28)
            value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sl.valueChanged.connect(lambda v, lab=value: lab.setText(str(v)))
            w = QWidget()
            w.setLayout(hbox(sl, value, spacing=10))
            add(text, w)
            self.fields[(sec, key)] = lambda sl=sl: sl.value()

        def resolution(kind, text):
            key = f"{kind}_resolution"
            current = settings.get("general", key)
            cb = QComboBox()
            names = {"1280x720": "HD · YouTube recommended", "1920x1080": "Full HD", "2560x1440": "QHD",
                     "3840x2160": "4K", "854x480": "SD", "1080x1920": "Full HD · Shorts recommended",
                     "720x1280": "HD", "1440x2560": "QHD", "2160x3840": "4K"}
            for res in RESOLUTION_PRESETS[kind]:
                cb.addItem(f"{res.replace('x', ' × ')}   {names.get(res, '')}", res)
            cb.addItem("Custom…", "custom")
            cb.setMinimumHeight(36)
            w_spin, h_spin = QSpinBox(), QSpinBox()
            cw, ch = (int(v) for v in current.split("x"))
            for sb, v in ((w_spin, cw), (h_spin, ch)):
                sb.setRange(256, 4096)
                sb.setValue(v)
                sb.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
                sb.setMinimumHeight(36)
                sb.setFixedWidth(82)
                sb.setSuffix(" px")
            times = QLabel("×")
            custom = QWidget()
            custom.setLayout(hbox(w_spin, times, h_spin, None, spacing=6))
            idx = cb.findData(current)
            cb.setCurrentIndex(idx if idx >= 0 else cb.count() - 1)
            custom.setVisible(cb.currentData() == "custom")
            cb.currentIndexChanged.connect(lambda _i, cb=cb, c=custom: c.setVisible(cb.currentData() == "custom"))
            box = QWidget()
            lay = QVBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(6)
            lay.addWidget(cb)
            lay.addWidget(custom)
            add(text, box)
            self.fields[("general", key)] = (
                lambda cb=cb, a=w_spin, b=h_spin: f"{a.value()}x{b.value()}" if cb.currentData() == "custom"
                else cb.currentData())

        def style(text):
            cb = QComboBox()
            for key, (name, _words) in STYLES.items():
                cb.addItem(name, key)
            cb.addItem("Other", "other")
            cb.setMinimumHeight(36)
            cb.setToolTip("Applied to every thumbnail. 'Let Model Decide' varies the look per thumbnail.")
            other = NeuLineEdit("Describe the style, e.g. macro food photography")
            current = settings.get("general", "style")
            idx = cb.findData(current)
            if idx >= 0:
                cb.setCurrentIndex(idx)
            else:
                cb.setCurrentIndex(cb.count() - 1)
                other.setText(current)
            other.setVisible(cb.currentData() == "other")
            cb.currentIndexChanged.connect(lambda _i: other.setVisible(cb.currentData() == "other"))
            box = QWidget()
            lay = QVBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(6)
            lay.addWidget(cb)
            lay.addWidget(other)
            add(text, box)

            def get(cb=cb, other=other):
                if cb.currentData() != "other":
                    return cb.currentData()
                typed = other.text().strip()
                if not typed:
                    raise ValueError("Type a style in the 'Other' field, or pick one from the list.")
                return typed
            self.fields[("general", "style")] = get

        def seconds(sec, key, text):
            sb = QSpinBox()
            sb.setRange(0, 3600)
            sb.setSingleStep(10)
            sb.setSuffix(" s")
            sb.setSpecialValueText("off")
            sb.setValue(int(settings.get(sec, key) or 0))
            sb.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            sb.setMinimumHeight(36)
            sb.setToolTip("One random snapshot per this many seconds of video (0 = no snapshots)")
            add(text, sb)
            self.fields[(sec, key)] = lambda sb=sb: sb.value()

        def strength(sec, key, text):
            sl = neu.NeuSlider(1, 10, round(float(settings.get(sec, key)) * 10))
            value = QLabel(f"{sl.value() / 10:.1f}")
            value.setFont(ui_font(11, QFont.Weight.Bold))
            value.setFixedWidth(36)
            value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sl.valueChanged.connect(lambda v, lab=value: lab.setText(f"{v / 10:.1f}"))
            sl.setToolTip("Low = stay close to the snapshot, high = the prompt matters more")
            w = QWidget()
            w.setLayout(hbox(sl, value, spacing=10))
            add(text, w)
            self.fields[(sec, key)] = lambda sl=sl: sl.value() / 10

        section("APP")
        combo("gui", "appearance", "Theme", {name: name.title() for name in THEMES})
        switch("auto", "remember", "Remember prompts and link")
        section("IMAGES")
        style("Style")
        resolution("video", "Video resolution")
        resolution("shorts", "Shorts resolution")
        slider("general", "video_count", "Video thumbnails")
        slider("general", "shorts_count", "Shorts thumbnails")
        allow_sw = switch("general", "allow_text", "Text in thumbnails")
        notext_sw = switch("general", "no_text", "No text in images")
        from .. import notext
        notext_sw.setToolTip("Every image is checked for text: it is regenerated with a new seed, and if text is "
                             "still there it gets painted out." if notext.available() else
                             "Add the 'No-text check' module with  iris -om  to enforce this. "
                             "Without it the prompt only asks for no text.")
        if not notext.available():
            hint = label("No-text check not installed: add it with  iris -om", "Muted", ui_font(9))
            form.addRow("", hint)
        # the two contradict each other: switching one on switches the other off
        allow_sw.toggled.connect(lambda on: on and notext_sw.setChecked(False))
        notext_sw.toggled.connect(lambda on: on and allow_sw.setChecked(False))
        combo("general", "image_format", "Image format")
        line("general", "output_dir", "Output folder", "", browse="dir")
        section("MODEL")
        combo("general", "backend", "Image model", {k: v["label"] for k, v in BACKEND_INFO.items()})
        line("general", "model_id", "Model repo override", "Hugging Face repo id (optional)")
        number("general", "steps", "Steps", 1, 100)
        number("general", "seed", "Seed", 0, 2_000_000_000, "random")
        combo("general", "offload", "CPU offload")
        combo("general", "device", "Device")
        section("AUTO MODE")
        combo("auto", "llm", "Language model", {"transformers": "Qwen via transformers (local)",
                                                 "ollama": "Ollama (local server)",
                                                 "none": "No LLM (metadata only)"})
        line("auto", "llm_model", "Transformers model")
        line("auto", "ollama_model", "Ollama model")
        line("auto", "language", "Caption language", "en")
        switch("auto", "whisper", "Transcribe if no captions")
        section("VIDEO SNAPSHOTS  ·  starting images in auto mode")
        seconds("auto", "snapshot_interval", "Snapshot every")
        number("auto", "max_snapshots", "Max snapshots", 1, 200, special=None)
        strength("auto", "snapshot_strength", "Change from snapshot")
        from .. import speech
        if speech.available():           # only offered when the speech extras are installed
            section("DICTATION")
            switch("speech", "allow_dictation", "Allow dictation")
            combo("speech", "dictation_model", "Speech model", {"tiny": "tiny (fastest)", "base": "base (default)",
                                                                "small": "small", "medium": "medium",
                                                                "large-v3": "large-v3 (most accurate)",
                                                                "turbo": "turbo (large, fast)"})
            line("speech", "dictation_language", "Language", "auto, en, it, ...")
        section("DEFAULTS FOR  iris -p / -n")
        line("prompt", "path", "Prompt .txt", "", browse="txt")
        line("theme", "path", "Theme .txt", "", browse="txt")

        self.error = label("", "Error")
        cancel = NeuButton("Cancel", min_width=110)
        cancel.clicked.connect(self.dismiss)
        save = NeuButton("Save", primary=True, min_width=130)
        save.clicked.connect(self.save)
        card.body.addWidget(self.error)
        card.body.addLayout(hbox(None, cancel, save))

        # the mouse wheel only scrolls the window; it never changes a setting
        from PySide6.QtWidgets import QAbstractSpinBox
        for w in self.findChildren(QComboBox) + self.findChildren(QAbstractSpinBox) \
                + self.findChildren(neu.NeuSlider):
            w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            w.installEventFilter(self)

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.Type.Wheel:
            QApplication.sendEvent(self.scroll.verticalScrollBar(), event)
            return True
        return super().eventFilter(obj, event)

    def dismiss(self) -> None:
        self._may_close = True
        self.close()

    def closeEvent(self, e):
        if self._may_close:
            e.accept()
        else:
            e.ignore()                         # Alt+F4 etc.: use Save or Cancel

    def _browse(self, edit: NeuLineEdit, kind: str) -> None:
        if kind == "dir":
            path = QFileDialog.getExistingDirectory(self, "Choose folder", edit.text() or str(Path.home()))
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Choose text file", edit.text() or str(Path.home()),
                                                  "Text files (*.txt);;All files (*)")
        if path:
            edit.setText(path)

    def save(self) -> None:
        values = {}
        try:            # validate everything first so a bad field saves nothing
            for (sec, key), getter in self.fields.items():
                value = getter()
                if key in ("output_dir", "llm_model", "ollama_model", "language") and not value:
                    continue
                if key == "dictation_language" and not value:
                    value = "auto"
                values[(sec, key)] = self.settings.normalize(sec, key, value)
        except (KeyError, ValueError) as exc:
            self.error.setText(str(exc))
            return
        for (sec, key), value in values.items():
            self.settings.data[sec][key] = value
        self.settings.save()
        if self.state is not None:
            self.state.set_remember(bool(self.settings.get("auto", "remember")))
        self.saved.emit()
        self.dismiss()


# ====================================================================== main window
class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.settings = Settings()
        self.state = State(session=True)
        self.worker: Worker | None = None
        self.snapshots: dict[str, list[str]] = {}       # link -> snapshot paths, this session only
        self.setWindowTitle("Iris")
        self.setWindowIcon(QIcon(neu.app_icon_pixmap(128)))
        self.resize(1120, 820)
        self.setMinimumSize(920, 700)
        self.stack = QStackedWidget()
        self.stack.setObjectName("Root")
        self.setCentralWidget(self.stack)
        self.input_page = InputPage(self)
        self.results_page = ResultsPage(self)
        self.results_page.back.connect(lambda: self.stack.setCurrentWidget(self.input_page))
        self.stack.addWidget(self.input_page)
        self.stack.addWidget(self.results_page)

    # ---------------------------------------------------------------- actions
    def open_settings(self) -> None:
        self.settings_dialog = SettingsDialog(self.settings, self.state)
        self.settings_dialog.saved.connect(self.on_settings_saved)
        self.settings_dialog.resize(780, 800)
        self.settings_dialog.show()

    def on_settings_saved(self) -> None:
        neu.apply_theme(self.settings.get("gui", "appearance"))
        self.input_page.refresh_format_tooltip()
        self.input_page.apply_dictation_visibility()

    def cycle_theme(self) -> None:
        names = list(THEMES)
        current = self.settings.get("gui", "appearance")
        nxt = names[(names.index(current) + 1) % len(names)] if current in names else names[0]
        self.settings.set("gui", "appearance", nxt)
        neu.apply_theme(nxt)

    def clear_status(self) -> None:
        self.input_page.status.setStyleSheet("")
        self.input_page.status.setText("")

    def start(self, analyze_only: bool) -> None:
        page = self.input_page
        if self.worker is not None and self.worker.isRunning():
            if not analyze_only:
                self.worker.hub.cancel()
                page.status.setText("Cancelling…")
            return
        mode = MODE_KEYS[page.format.index()]
        page.status.setText("")
        page.status.setObjectName("Muted")
        page.status.setStyleSheet("")
        settings = self.settings

        if page.is_auto:
            link = page.link_edit.text().strip()
            prompt, theme = page.current_inputs()
            stale = link and link != self.state.link
            need_analysis = analyze_only or stale or not (prompt and theme)
            if need_analysis and not link:
                return self.show_error("Paste a YouTube link first.")
            if not need_analysis:
                return self._run_generation(prompt, theme, mode, link=link)

            def job(worker: Worker, hub: ProgressHub):
                from ..auto import analyze
                result = analyze(link, settings, hub)
                worker.analyzed.emit(result)
                if analyze_only:
                    return None
                return result.prompt, result.theme, generate(result.prompt, result.theme, mode, settings, hub,
                                                             snapshots=result.snapshots)

            self._launch(job, on_analyzed=lambda r: self._fill_auto(r, link))
            return

        prompt, theme = page.current_inputs()
        if not prompt or not theme:
            return self.show_error("Enter both a prompt and a theme.")
        self._run_generation(prompt, theme, mode)

    def _run_generation(self, prompt: str, theme: str, mode: str, link: str = "") -> None:
        settings = self.settings
        if not self.input_page.is_auto:
            self.state.set("prompt", prompt)
            self.state.set("theme", theme)
            self._launch(lambda w, hub: (prompt, theme, generate(prompt, theme, mode, settings, hub)))
            return
        # auto mode: inputs are only kept on disk if "remember" is on; the video's snapshots
        # (kept for this session) are the starting images, even if the prompt was edited
        self.state.set("auto_prompt", prompt)
        self.state.set("auto_theme", theme)
        cached = self.snapshots.get(link)
        want = float(settings.get("auto", "snapshot_interval") or 0) > 0

        def job(worker: Worker, hub: ProgressHub):
            shots = cached
            if shots is None and want:          # e.g. link remembered from an earlier session
                from ..auto import snapshots_only
                shots, _warnings = snapshots_only(link, settings, hub)
                worker.analyzed.emit(("snapshots", link, shots))
            return prompt, theme, generate(prompt, theme, mode, settings, hub, snapshots=shots)

        self._launch(job, on_analyzed=self._store_snapshots)

    def _store_snapshots(self, payload) -> None:
        _kind, link, shots = payload
        self.snapshots[link] = shots

    def _fill_auto(self, result, link: str) -> None:
        page = self.input_page
        page.auto_prompt.setText(result.prompt)
        page.auto_theme.setText(result.theme)
        self.state.set("link", link)
        self.state.set("auto_prompt", result.prompt)
        self.state.set("auto_theme", result.theme)
        self.snapshots[link] = result.snapshots
        notes = list(result.warnings)
        if result.snapshots:
            notes.append(f"{len(result.snapshots)} video snapshots will be used as starting images.")
        self._notes = " ".join(notes)
        page.status.setText(self._notes)

    def _launch(self, job, on_analyzed=None) -> None:
        page = self.input_page
        self.worker = Worker(job)
        self.worker.progress.connect(page.on_progress)
        if on_analyzed:
            self.worker.analyzed.connect(on_analyzed)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self.show_error)
        self.worker.cancelled.connect(lambda: page.status.setText("Cancelled."))
        self.worker.finished.connect(lambda: page.set_busy(False))
        page.set_busy(True)
        self.worker.start()

    def _on_done(self, result) -> None:
        if not result:
            self.input_page.status.setText(("Prompt and theme are ready. Edit them if you like, then Generate. "
                                            + getattr(self, "_notes", "")).strip())
            return
        prompt, theme, thumbs = result
        self.input_page.progress_card.hide()
        self.results_page.show_results(thumbs, prompt, theme)
        self.stack.setCurrentWidget(self.results_page)

    def show_error(self, message: str) -> None:
        st = self.input_page.status
        st.setStyleSheet(f"color: {neu.T.danger};")
        st.setText(message)

    def closeEvent(self, e):
        page = self.input_page
        self.state.set("prompt", page.prompt_edit.text())
        self.state.set("theme", page.theme_edit.text())
        self.state.set("link", page.link_edit.text())          # written to disk only when remembering
        self.state.set("auto_prompt", page.auto_prompt.text())
        self.state.set("auto_theme", page.auto_theme.text())
        page.stop_recording_quietly()
        if self.worker is not None and self.worker.isRunning():
            self.worker.hub.cancel()
            self.worker.wait(5000)
        super().closeEvent(e)


def make_app() -> QApplication:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Iris")
    app.setFont(ui_font(10.5))
    neu.apply_theme(Settings().get("gui", "appearance"))
    if sys.platform == "win32":
        try:  # own taskbar icon instead of python.exe's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("iris.thumbnails")
        except Exception:
            pass
    return app


def main() -> int:
    app = make_app()
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
