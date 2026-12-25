"""Theme-aware icons for deploy, redeploy, and restore actions."""

from pathlib import Path
from typing import Callable, Optional
from urllib.parse import unquote, urlparse

from .qt_compat import (
    COMPOSITION_SOURCE_IN,
    EVENT_STYLE_CHANGE,
    PALETTE_ACTIVE_GROUP,
    PALETTE_WINDOW_TEXT,
    QApplication,
    QColor,
    QIcon,
    QObject,
    QPainter,
    QPixmap,
    QSize,
    QTimer,
    QToolButton,
)

_ICON_DIR = Path(__file__).resolve().parent / "icons"
_ICON_SIZES = (24, 32, 48, 256)
_ACTIONS = ("deploy", "redeploy", "restore")
_CYBERPUNK_STYLESHEETS = ("cyberpunk-2077", "cyberpunk-2077-small")


def stylesheet_file_name(stylesheet: str) -> str:
    text = str(stylesheet or "").strip()
    if not text:
        return ""
    path = urlparse(text).path if text.lower().startswith("file:") else text
    return unquote(path).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def is_cyberpunk_stylesheet(stylesheet: str) -> bool:
    name = stylesheet_file_name(stylesheet)
    if not name.casefold().endswith(".qss"):
        return False
    return name[:-4].casefold() in _CYBERPUNK_STYLESHEETS


def _active_stylesheet() -> str:
    try:
        app = QApplication.instance()
        return str(app.styleSheet() or "") if app is not None else ""
    except Exception:
        return ""


def _palette_color(palette, role):
    if PALETTE_ACTIVE_GROUP is not None:
        return palette.color(PALETTE_ACTIVE_GROUP, role)
    return palette.color(role)


def _text_color(widget):
    if widget is not None:
        try:
            widget.ensurePolished()
            return _palette_color(widget.palette(), widget.foregroundRole())
        except Exception:
            pass
    try:
        app = QApplication.instance()
        if app is not None:
            probe = QToolButton()
            style = app.style()
            if style is not None:
                style.polish(probe)
            return _palette_color(probe.palette(), probe.foregroundRole())
    except Exception:
        pass
    try:
        app = QApplication.instance()
        if app is not None:
            return _palette_color(app.palette(), PALETTE_WINDOW_TEXT)
    except Exception:
        pass
    return QColor()


def _tinted_pixmap(path: Path, color: QColor) -> QPixmap:
    source = QPixmap(str(path))
    if source.isNull():
        return source
    tinted = QPixmap(source)
    painter = QPainter(tinted)
    try:
        painter.setCompositionMode(COMPOSITION_SOURCE_IN)
        painter.fillRect(tinted.rect(), color)
    finally:
        painter.end()
    return tinted


def theme_icon(action: str, widget=None) -> QIcon:
    """Return the themed icon for deploy, redeploy, or restore."""
    icon = QIcon()
    if action not in _ACTIONS:
        return icon
    cyberpunk = is_cyberpunk_stylesheet(_active_stylesheet())
    color = None
    for size in _ICON_SIZES:
        folder = "cyberpunk" if cyberpunk else "mono"
        path = _ICON_DIR / folder / f"{action}_{size}.png"
        if not path.is_file():
            continue
        if cyberpunk:
            icon.addFile(str(path), QSize(size, size))
            continue
        if color is None:
            color = _text_color(widget)
        tinted = _tinted_pixmap(path, color)
        if not tinted.isNull():
            icon.addPixmap(tinted)
    return icon


class ThemeWatcher(QObject):
    """Coalesce stylesheet changes into one icon refresh callback."""

    def __init__(self, callback: Callable[[], None], parent=None):
        super().__init__(parent)
        self._callback = callback
        self._pending = False

    def eventFilter(self, watched, event) -> bool:
        try:
            if event is not None and event.type() == EVENT_STYLE_CHANGE:
                self._schedule()
        except Exception:
            pass
        return False

    def _schedule(self) -> None:
        if self._pending:
            return
        self._pending = True
        QTimer.singleShot(0, self._fire)

    def _fire(self) -> None:
        self._pending = False
        try:
            self._callback()
        except Exception:
            pass
