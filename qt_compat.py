"""Expose the same Qt imports through PySide6, PyQt6, or PyQt5 in that order."""
try:
    from PySide6.QtWidgets import (
        QDialog, QVBoxLayout, QHBoxLayout, QLabel,
        QLineEdit, QPushButton, QPlainTextEdit, QFileDialog,
        QMessageBox, QCheckBox, QProgressBar, QComboBox, QSpinBox,
        QTabWidget, QWidget,
        QListWidget, QListWidgetItem,
        QTextBrowser,
    )
    from PySide6.QtCore import Qt, QThread, Signal as pyqtSignal, QObject, QWaitCondition, QMutex
    from PySide6.QtGui import QDragEnterEvent, QDropEvent, QIcon
    QT_NAME = "PySide6"
except ImportError:
    try:
        from PyQt6.QtWidgets import (
            QDialog, QVBoxLayout, QHBoxLayout, QLabel,
            QLineEdit, QPushButton, QPlainTextEdit, QFileDialog,
            QMessageBox, QCheckBox, QProgressBar, QComboBox, QSpinBox,
            QTabWidget, QWidget,
            QListWidget, QListWidgetItem,
            QTextBrowser,
        )
        from PyQt6.QtCore import Qt, QThread, pyqtSignal, QObject, QWaitCondition, QMutex
        from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QIcon
        QT_NAME = "PyQt6"
    except ImportError:
        from PyQt5.QtWidgets import (
            QDialog, QVBoxLayout, QHBoxLayout, QLabel,
            QLineEdit, QPushButton, QPlainTextEdit, QFileDialog,
            QMessageBox, QCheckBox, QProgressBar, QComboBox, QSpinBox,
            QTabWidget, QWidget,
            QListWidget, QListWidgetItem,
            QTextBrowser,
        )
        from PyQt5.QtCore import Qt, QThread, pyqtSignal, QObject, QWaitCondition, QMutex
        from PyQt5.QtGui import QDragEnterEvent, QDropEvent, QIcon
        QT_NAME = "PyQt5"

__all__ = [
    "QT_NAME",
    "QDialog", "QVBoxLayout", "QHBoxLayout", "QLabel",
    "QLineEdit", "QPushButton", "QPlainTextEdit", "QFileDialog",
    "QMessageBox", "QCheckBox", "QProgressBar", "QComboBox", "QSpinBox",
    "QTabWidget", "QWidget",
    "QListWidget", "QListWidgetItem",
    "QTextBrowser",
    "Qt", "QThread", "pyqtSignal", "QObject", "QWaitCondition", "QMutex",
    "QDragEnterEvent", "QDropEvent", "QIcon",
]
