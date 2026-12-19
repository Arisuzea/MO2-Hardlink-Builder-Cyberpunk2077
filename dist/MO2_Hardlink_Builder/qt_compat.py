"""Expose the same Qt imports through PySide6, PyQt6, or PyQt5 in that order."""

try:
    from PySide6.QtWidgets import (
        QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QLabel,
        QLineEdit, QPushButton, QPlainTextEdit, QFileDialog, QFrame,
        QMessageBox, QCheckBox, QProgressBar, QProgressDialog, QComboBox,
        QSpinBox, QTabWidget, QWidget, QListWidget, QListWidgetItem,
        QTextBrowser, QToolBar, QToolButton, QMenu, QSizePolicy, QStyle,
        QScrollArea,
    )
    from PySide6.QtCore import Qt, QThread, Signal as pyqtSignal, QObject, QWaitCondition, QMutex, QTimer
    from PySide6.QtGui import QDragEnterEvent, QDropEvent, QIcon, QAction
    QT_NAME = "PySide6"
except ImportError:
    try:
        from PyQt6.QtWidgets import (
            QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QLabel,
            QLineEdit, QPushButton, QPlainTextEdit, QFileDialog, QFrame,
            QMessageBox, QCheckBox, QProgressBar, QProgressDialog, QComboBox,
            QSpinBox, QTabWidget, QWidget, QListWidget, QListWidgetItem,
            QTextBrowser, QToolBar, QToolButton, QMenu, QSizePolicy, QStyle,
            QScrollArea,
        )
        from PyQt6.QtCore import Qt, QThread, pyqtSignal, QObject, QWaitCondition, QMutex, QTimer
        from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QIcon, QAction
        QT_NAME = "PyQt6"
    except ImportError:
        from PyQt5.QtWidgets import (
            QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QLabel,
            QLineEdit, QPushButton, QPlainTextEdit, QFileDialog, QFrame,
            QMessageBox, QCheckBox, QProgressBar, QProgressDialog, QComboBox,
            QSpinBox, QTabWidget, QWidget, QListWidget, QListWidgetItem,
            QTextBrowser, QToolBar, QToolButton, QMenu, QSizePolicy, QStyle,
            QAction, QScrollArea,
        )
        from PyQt5.QtCore import Qt, QThread, pyqtSignal, QObject, QWaitCondition, QMutex, QTimer
        from PyQt5.QtGui import QDragEnterEvent, QDropEvent, QIcon
        QT_NAME = "PyQt5"

_ALIGN = getattr(Qt, "AlignmentFlag", Qt)
ALIGN_RIGHT = getattr(_ALIGN, "AlignRight")
ALIGN_LEFT = getattr(_ALIGN, "AlignLeft")
ALIGN_TOP = getattr(_ALIGN, "AlignTop")
TEXT_SELECTABLE_BY_MOUSE = getattr(getattr(Qt, "TextInteractionFlag", Qt), "TextSelectableByMouse")
WINDOW_MODAL = getattr(getattr(Qt, "WindowModality", Qt), "WindowModal")
TOOL_BUTTON_TEXT_BESIDE_ICON = getattr(
    getattr(Qt, "ToolButtonStyle", Qt), "ToolButtonTextBesideIcon"
)
_TOOL_BUTTON_POPUP = getattr(QToolButton, "ToolButtonPopupMode", QToolButton)
TOOL_BUTTON_MENU_BUTTON_POPUP = getattr(_TOOL_BUTTON_POPUP, "MenuButtonPopup")
WINDOW_FLAG_CLOSE = getattr(getattr(Qt, "WindowType", Qt), "WindowCloseButtonHint")

__all__ = [
    "QT_NAME", "QDialog", "QVBoxLayout", "QHBoxLayout", "QFormLayout", "QGridLayout",
    "QLabel", "QLineEdit", "QPushButton", "QPlainTextEdit", "QFileDialog", "QFrame",
    "QMessageBox", "QCheckBox", "QProgressBar", "QProgressDialog", "QComboBox",
    "QSpinBox", "QTabWidget", "QWidget", "QListWidget", "QListWidgetItem",
    "QTextBrowser", "QToolBar", "QToolButton", "QMenu", "QSizePolicy", "QStyle", "QScrollArea",
    "Qt", "QThread", "pyqtSignal", "QObject", "QWaitCondition", "QMutex", "QTimer",
    "QDragEnterEvent", "QDropEvent", "QIcon", "QAction",
    "ALIGN_RIGHT", "ALIGN_LEFT", "ALIGN_TOP", "TEXT_SELECTABLE_BY_MOUSE",
    "WINDOW_MODAL", "TOOL_BUTTON_TEXT_BESIDE_ICON", "TOOL_BUTTON_MENU_BUTTON_POPUP",
    "WINDOW_FLAG_CLOSE",
]
