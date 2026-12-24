"""Voice to Text: drop in voice messages, get text. Runs entirely on this PC."""
import ctypes
import html
import os
import queue
import re
import sys
import tempfile
import threading
import wave
import winsound
from datetime import datetime
from itertools import groupby
from pathlib import Path

# pythonw has no console, and some libraries fail when these are None.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from engine import APP_DIR, MODEL_DIR, SAMPLE_RATE, Engine

AUDIO_TYPES = {".ogg", ".opus", ".mp3", ".m4a", ".wav"}
MODEL_BYTES = 3.09e9
WORDS_FILE = APP_DIR / "words.txt"

STYLE = """
QWidget { background: #16181d; color: #e4e6eb; font-family: "Segoe UI"; font-size: 14px; }
QLabel { background: transparent; }
#title { font-size: 20px; font-weight: 600; }
#muted { color: #969ca8; font-size: 12px; }
#status { color: #8fc7a3; font-size: 12px; }
#status[warn="true"] { color: #f0b45a; }
#drop { background: #1b1e25; border: 1px dashed #414754; border-radius: 10px; color: #969ca8; padding: 20px; }
#drop[active="true"] { border-color: #6ea8fe; color: #e4e6eb; }
#card { background: #1f222a; border: 1px solid #1f222a; border-radius: 10px; }
#card:hover { border-color: #353a47; }
#card[playing="true"] { border-color: #6ea8fe; }
#name { font-weight: 600; }
QPushButton { background: #2a2e38; border: 1px solid transparent; border-radius: 6px; padding: 7px 14px; }
QPushButton:hover { background: #353a47; }
QPushButton:focus { border-color: #6ea8fe; }
QPushButton:disabled { color: #626875; background: #1f222a; }
QPlainTextEdit { background: #1f222a; border: 1px solid #2f343f; border-radius: 8px; padding: 6px; }
QLineEdit { background: #1f222a; border: 1px solid #2f343f; border-radius: 6px; padding: 7px 10px; }
QLineEdit:focus { border-color: #6ea8fe; }
QProgressBar { background: #2a2e38; border: none; border-radius: 2px; }
QProgressBar::chunk { background: #6ea8fe; border-radius: 2px; }
QScrollArea { border: none; }
QScrollBar:vertical { background: transparent; width: 10px; }
QScrollBar::handle:vertical { background: #3a3f4c; border-radius: 5px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""


def label(text="", name="", wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def button(text, on_click):
    widget = QPushButton(text)
    widget.clicked.connect(lambda: on_click())
    return widget


def set_flag(widget, flag, value):
    widget.setProperty(flag, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def format_length(seconds):
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def load_words():
    if not WORDS_FILE.exists():
        return []
    return split_words(WORDS_FILE.read_text(encoding="utf-8"))


def split_words(text):
    return [word.strip() for word in text.replace(",", "\n").splitlines() if word.strip()]


class Worker(QObject):
    """Does all the slow work on one background thread. Talks to the window through signals only."""

    status = Signal(str, bool)  # text, is a warning
    downloading = Signal(bool)
    progress = Signal(object, float)
    audio_ready = Signal(object, object)
    done = Signal(object, object)
    failed = Signal(object, str)

    def __init__(self, words):
        super().__init__()
        self.words = words
        self.engine = Engine()
        self.jobs = queue.PriorityQueue()

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        try:
            self.status.emit("Getting ready", False)
            if not self.engine.find_model():
                self.downloading.emit(True)
                try:
                    self.engine.download()
                finally:
                    self.downloading.emit(False)
            self.status.emit("Loading the model", False)
            self.engine.load()
        except Exception as error:
            self.status.emit(f"Could not get the model ready. Close the app and open it again to retry. ({error})", True)
            return
        self.report_device()
        while True:
            card = self.jobs.get()[-1]
            try:
                self.work_on(card, self.words)
            except Exception as error:
                self.failed.emit(card, str(error))

    def report_device(self):
        if self.engine.on_gpu:
            self.status.emit(f"Running on the graphics card ({self.engine.compute_type})", False)
        else:
            self.status.emit(
                "The graphics card could not be used, so this is running on the processor and will be much slower. "
                f"Reason: {self.engine.fallback_reason}", True)

    def work_on(self, card, words):
        self.progress.emit(card, 0.0)
        audio = self.engine.read_audio(card.path)
        self.audio_ready.emit(card, (audio * 32767).astype("int16"))

        def on_progress(fraction):
            self.progress.emit(card, fraction)

        try:
            parts = self.engine.transcribe(audio, words, on_progress)
        except Exception as error:
            if not self.engine.on_gpu:
                raise
            self.engine.use_cpu(error)
            self.report_device()
            parts = self.engine.transcribe(audio, words, on_progress)
        self.done.emit(card, parts)


class Body(QLabel):
    """The text of one message. Clicking a sentence follows its link, clicking around it counts as the row."""

    row_clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.setTextFormat(Qt.RichText)
        self.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.followed_link = False
        self.linkActivated.connect(lambda: setattr(self, "followed_link", True))

    def mouseReleaseEvent(self, event):
        self.followed_link = False
        super().mouseReleaseEvent(event)
        event.accept()  # otherwise Qt also passes the click on to the row
        if event.button() == Qt.LeftButton and not self.followed_link and not self.hasSelectedText():
            self.row_clicked.emit()


class Card(QFrame):
    """One audio file: its name, date, length, progress and text. Click it to listen."""

    def __init__(self, path, modified, on_click):
        super().__init__()
        self.setObjectName("card")
        self.path = path
        self.modified = modified
        self.on_click = on_click
        self.audio = None
        self.playing = False
        self.parts = None
        self.highlighted = []
        self.finished = False
        self.seconds = None
        self.state = "Waiting"

        self.meta = label(name="muted")
        self.copy_button = button("Copy", lambda: QApplication.clipboard().setText(self.text()))
        self.copy_button.setEnabled(False)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.body = Body()
        self.body.linkActivated.connect(lambda link: self.on_click(self, int(link)))
        self.body.row_clicked.connect(lambda: self.on_click(self, None))
        self.body.hide()

        heading = QVBoxLayout()
        heading.setSpacing(2)
        name = label(path.name, "name", wrap=True)
        name.setToolTip(str(path))
        heading.addWidget(name)
        heading.addWidget(self.meta)
        top = QHBoxLayout()
        top.addLayout(heading, 1)
        top.addWidget(self.copy_button, 0, Qt.AlignTop)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        layout.addLayout(top)
        layout.addWidget(self.bar)
        layout.addWidget(self.body)
        self.refresh()

    def details(self):
        text = datetime.fromtimestamp(self.modified).strftime("%d %b %Y, %H:%M")
        return text if self.seconds is None else f"{text}  |  {format_length(self.seconds)}"

    def refresh(self):
        extras = [self.state, "Playing, click to stop" if self.playing else ""]
        self.meta.setText("  |  ".join([self.details(), *filter(None, extras)]))

    def mousePressEvent(self, event):
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.on_click(self, None)

    def text(self):
        return "".join(part.text for part in self.parts or [])

    def set_audio(self, audio):
        self.audio = audio
        self.seconds = len(audio) / SAMPLE_RATE
        self.setCursor(Qt.PointingHandCursor)
        self.refresh()

    def set_playing(self, playing):
        self.playing = playing
        set_flag(self, "playing", playing)
        self.refresh()
        self.refresh()

    def set_progress(self, fraction):
        self.bar.setValue(round(fraction * 100))
        self.state = f"Working, {round(fraction * 100)}%"
        self.refresh()

    def show_result(self, parts):
        self.parts = parts
        self.finish(self.body_html([]) or "<i>No speech found.</i>", "")
        self.copy_button.setEnabled(bool(parts))

    def body_html(self, keywords):
        """The text as links, one per part, with the keywords highlighted."""
        text = self.text()
        marked = set()
        for keyword in keywords:
            for match in re.finditer(re.escape(keyword), text, re.IGNORECASE):
                marked.update(range(*match.span()))
        pieces = []
        position = 0
        for index, part in enumerate(self.parts):
            look = "color:#f0b45a; text-decoration:underline" if part.unsure else "color:#e4e6eb; text-decoration:none"
            words = part.text.lstrip()
            position += len(part.text) - len(words)
            inner = ""
            for is_marked, group in groupby(range(position, position + len(words)), marked.__contains__):
                run = html.escape("".join(text[at] for at in group))
                inner += f'<span style="background-color:#2f5fae; color:#ffffff;">{run}</span>' if is_marked else run
            position += len(words)
            space = " " if words != part.text else ""
            pieces.append(f'{space}<a href="{index}" style="{look};">{inner}</a>')
        return "".join(pieces)

    def search(self, keywords):
        """Show this row only if its text has every keyword."""
        text = self.text()
        found = all(re.search(re.escape(keyword), text, re.IGNORECASE) for keyword in keywords)
        if self.parts and self.highlighted != (keywords if found else []):
            self.highlighted = keywords if found else []
            self.body.setText(self.body_html(self.highlighted))
        self.setVisible(found)
        return found

    def show_error(self, message):
        self.finish(f'<span style="color:#f28b82;">Could not turn this file into text. {html.escape(message)}</span>', "Failed")

    def finish(self, body, state):
        self.finished = True
        self.state = state
        self.bar.hide()
        self.body.setText(body)
        self.body.show()
        self.refresh()


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Voice to Text")
        self.setWindowIcon(QIcon(str(APP_DIR / "app.ico")))
        self.resize(980, 720)
        self.setAcceptDrops(True)
        self.cards = []
        self.clip_file = Path(tempfile.gettempdir()) / f"voice-to-text-{os.getpid()}.wav"

        self.status = label("Starting", "status", wrap=True)
        self.drop = label("Drop voice messages or a folder here", "drop")
        self.drop.setAlignment(Qt.AlignCenter)
        self.note = label("", "muted", wrap=True)
        self.copy_all = button("Copy all", lambda: QApplication.clipboard().setText(self.all_text()))
        self.save = button("Save as .txt", self.save_text)
        self.clear = button("Clear list", self.clear_list)
        self.clear.setToolTip("Empties this list. Your audio files are not touched.")

        buttons = QHBoxLayout()
        buttons.addWidget(button("Choose files", self.pick_files))
        buttons.addWidget(button("Choose folder", self.pick_folder))
        buttons.addStretch()
        for widget in (self.copy_all, self.save, self.clear):
            buttons.addWidget(widget)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search messages (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        QShortcut(QKeySequence.Find, self, lambda: (self.search.setFocus(), self.search.selectAll()))
        QShortcut(QKeySequence(Qt.Key_Escape), self.search, self.search.clear, context=Qt.WidgetShortcut)

        holder = QWidget()
        self.list = QVBoxLayout(holder)
        self.list.setContentsMargins(0, 0, 6, 0)
        self.list.setSpacing(10)
        self.list.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(holder)

        left = QVBoxLayout()
        left.setSpacing(12)
        left.addWidget(label("Voice to Text", "title"))
        left.addWidget(self.status)
        left.addWidget(self.drop)
        left.addLayout(buttons)
        left.addWidget(self.search)
        left.addWidget(self.note)
        left.addWidget(scroll, 1)

        words = load_words()
        editor = QPlainTextEdit("\n".join(words))
        editor.setAcceptDrops(False)
        editor.textChanged.connect(lambda: self.save_words(editor.toPlainText()))
        side = QWidget()
        side.setFixedWidth(210)
        right = QVBoxLayout(side)
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(label("Names and words", "name"))
        right.addWidget(label("One per line. Whisper uses these as spelling hints for files it has not started yet. "
                              "Saved as you type.", "muted", wrap=True))
        right.addWidget(editor, 1)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(22)
        layout.addLayout(left, 1)
        layout.addWidget(side)

        self.playing = None  # the (card, part) being played
        self.play_timer = QTimer(self, singleShot=True)
        self.play_timer.timeout.connect(self.stop)
        self.download_timer = QTimer(self, interval=1000)
        self.download_timer.timeout.connect(self.show_download)
        self.worker = Worker(words)
        self.worker.status.connect(self.set_status)
        self.worker.downloading.connect(self.set_downloading)
        self.worker.progress.connect(lambda card, value: card.set_progress(value))
        self.worker.audio_ready.connect(lambda card, audio: card.set_audio(audio))
        self.worker.done.connect(self.card_done)
        self.worker.failed.connect(self.card_failed)
        self.refresh()

    # Status and model download

    def set_status(self, text, warn):
        self.status.setText(text)
        set_flag(self.status, "warn", warn)

    def set_downloading(self, active):
        if active:
            self.show_download()
            self.download_timer.start()
        else:
            self.download_timer.stop()

    def show_download(self):
        size = 0
        for path in MODEL_DIR.glob("*/blobs/*"):
            try:
                size += path.stat().st_size
            except OSError:
                pass
        percent = min(99, int(size / MODEL_BYTES * 100))
        self.set_status(f"First run: downloading the Whisper model, {percent}% of about 3 GB. "
                        "Files you add now will start when it is ready.", False)

    # Adding files

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            # Always a copy, so Windows never treats the drop as moving the originals.
            event.setDropAction(Qt.CopyAction)
            event.accept()
            set_flag(self.drop, "active", True)

    def dragMoveEvent(self, event):
        event.setDropAction(Qt.CopyAction)
        event.accept()

    def dragLeaveEvent(self, event):
        set_flag(self.drop, "active", False)

    def dropEvent(self, event):
        set_flag(self.drop, "active", False)
        event.setDropAction(Qt.CopyAction)
        event.accept()
        self.add_paths([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])

    def pick_files(self):
        kinds = " ".join(f"*{ending}" for ending in sorted(AUDIO_TYPES))
        self.add_paths(QFileDialog.getOpenFileNames(self, "Choose voice messages", "", f"Audio ({kinds})")[0])

    def pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder")
        if folder:
            self.add_paths([folder])

    def add_paths(self, paths):
        found = []
        for path in map(Path, paths):
            try:
                found.extend(path.iterdir() if path.is_dir() else [path])
            except OSError:
                pass
        audio = {path.resolve() for path in found if path.suffix.lower() in AUDIO_TYPES and path.is_file()}
        new = audio - {card.path for card in self.cards}
        for path in new:
            card = Card(path, path.stat().st_mtime, self.play)
            self.cards.append(card)
            self.worker.jobs.put((card.modified, path.name, id(card), card))
        self.cards.sort(key=lambda card: (card.modified, card.path.name))
        for index, card in enumerate(self.cards):
            if self.list.indexOf(card) != index:
                self.list.insertWidget(index, card)
        self.refresh()
        if new:
            self.search.clear()
        if not audio:
            self.note.setText("No ogg, opus, mp3, m4a or wav files found there.")
        elif not new:
            self.note.setText("Those files are already in the list.")

    # Results

    def card_done(self, card, parts):
        card.show_result(parts)
        self.refresh()

    def card_failed(self, card, message):
        card.show_error(message)
        self.refresh()

    def refresh(self):
        finished = sum(card.finished for card in self.cards)
        has_text = any(card.parts for card in self.cards)
        self.copy_all.setEnabled(has_text)
        self.save.setEnabled(has_text)
        self.clear.setEnabled(bool(self.cards) and finished == len(self.cards))
        keywords = self.search.text().split()
        matches = sum([card.search(keywords) for card in self.cards])
        if self.playing and self.playing[0].isHidden():
            self.stop()
        if self.cards and keywords:
            self.note.setText(f"{matches} of {len(self.cards)} messages match.")
        elif self.cards:
            unsure = any(part.unsure for card in self.cards for part in card.parts or [])
            self.note.setText(f"{finished} of {len(self.cards)} done."
                              + (" Click a row to hear it all, or a sentence to hear it from there." if finished else "")
                              + (" Orange: Whisper was unsure." if unsure else ""))

    def all_text(self):
        return "\n\n".join(f"{card.path.name}\n{card.details()}\n{card.text()}" for card in self.cards if card.parts)

    def save_text(self):
        name = f"voice messages {datetime.now():%Y-%m-%d}.txt"
        path = QFileDialog.getSaveFileName(self, "Save as .txt", str(Path.home() / "Documents" / name), "Text (*.txt)")[0]
        if not path:
            return
        if Path(path).suffix.lower() != ".txt":
            QMessageBox.warning(self, "Not saved", "Please use a file name that ends in .txt")
            return
        try:
            Path(path).write_text(self.all_text() + "\n", encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, "Not saved", str(error))
        else:
            self.note.setText(f"Saved to {path}")

    def clear_list(self):
        self.stop()
        for card in self.cards:
            self.list.removeWidget(card)
            card.deleteLater()
        self.cards = []
        self.search.clear()
        self.note.clear()
        self.refresh()

    def save_words(self, text):
        self.worker.words = split_words(text)
        try:
            WORDS_FILE.write_text("\n".join(self.worker.words) + "\n", encoding="utf-8")
        except OSError as error:
            self.note.setText(f"Could not save the word list: {error}")

    # Listening again

    def play(self, card, index):
        """Play a whole message, or play on from one part. The same click again stops it."""
        if card.audio is None:
            return
        again = self.playing and self.playing[0] is card and index in (None, self.playing[1])
        self.stop()
        if again:
            return
        # Start slightly early, and earlier still for unsure words so they can be heard in context.
        start = 0 if index is None else max(0, card.parts[index].start - (1 if card.parts[index].unsure else 0.2))
        clip = card.audio[int(start * SAMPLE_RATE):]
        try:
            with wave.open(str(self.clip_file), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(SAMPLE_RATE)
                out.writeframes(clip.tobytes())
            winsound.PlaySound(str(self.clip_file), winsound.SND_FILENAME | winsound.SND_ASYNC)
        except (OSError, RuntimeError) as error:
            self.note.setText(f"Could not play the audio: {error}")
            return
        self.playing = (card, index)
        card.set_playing(True)
        self.play_timer.start(int(len(clip) / SAMPLE_RATE * 1000) + 300)

    def stop(self):
        winsound.PlaySound(None, 0)
        self.play_timer.stop()
        if self.playing:
            self.playing[0].set_playing(False)
            self.playing = None

    def closeEvent(self, event):
        self.stop()
        try:
            self.clip_file.unlink(missing_ok=True)
        except OSError:
            pass


def main():
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("voice-to-text")
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Window()
    window.show()
    window.worker.start()
    app.exec()
    # Leave at once, even if Whisper is still in the middle of a file.
    os._exit(0)


if __name__ == "__main__":
    main()
