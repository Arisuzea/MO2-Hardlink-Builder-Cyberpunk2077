"""Expose the same Qt imports through PySide6, PyQt6, or PyQt5 in that order."""

try:
    from PySide6.QtWidgets import (
        QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QLabel,
        QLineEdit, QPushButton, QPlainTextEdit, QFileDialog, QFrame,
        QMessageBox, QCheckBox, QProgressBar, QProgressDialog, QComboBox,
        QSpinBox, QTabWidget, QWidget, QListWidget, QListWidgetItem,
        QTextBrowser, QToolBar, QToolButton, QMenu, QSizePolicy, QStyle,
        QScrollArea, QTableView, QSplitter, QStyledItemDelegate, QHeaderView,
        QAbstractItemView, QStyleOptionComboBox,
    )
    from PySide6.QtCore import (
        Qt, QThread, Signal as pyqtSignal, QObject, QWaitCondition, QMutex, QTimer,
        QAbstractTableModel, QSortFilterProxyModel, QModelIndex, QSettings,
    )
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
            QScrollArea, QTableView, QSplitter, QStyledItemDelegate, QHeaderView,
            QAbstractItemView, QStyleOptionComboBox,
        )
        from PyQt6.QtCore import (
            Qt, QThread, pyqtSignal, QObject, QWaitCondition, QMutex, QTimer,
            QAbstractTableModel, QSortFilterProxyModel, QModelIndex, QSettings,
        )
        from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QIcon, QAction
        QT_NAME = "PyQt6"
    except ImportError:
        from PyQt5.QtWidgets import (
            QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QLabel,
            QLineEdit, QPushButton, QPlainTextEdit, QFileDialog, QFrame,
            QMessageBox, QCheckBox, QProgressBar, QProgressDialog, QComboBox,
            QSpinBox, QTabWidget, QWidget, QListWidget, QListWidgetItem,
            QTextBrowser, QToolBar, QToolButton, QMenu, QSizePolicy, QStyle,
            QAction, QScrollArea, QTableView, QSplitter, QStyledItemDelegate,
            QHeaderView, QAbstractItemView, QStyleOptionComboBox,
        )
        from PyQt5.QtCore import (
            Qt, QThread, pyqtSignal, QObject, QWaitCondition, QMutex, QTimer,
            QAbstractTableModel, QSortFilterProxyModel, QModelIndex, QSettings,
        )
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
_ITEM_DATA_ROLE = getattr(Qt, "ItemDataRole", Qt)
DISPLAY_ROLE = getattr(_ITEM_DATA_ROLE, "DisplayRole")
EDIT_ROLE = getattr(_ITEM_DATA_ROLE, "EditRole")
TOOLTIP_ROLE = getattr(_ITEM_DATA_ROLE, "ToolTipRole")
DECORATION_ROLE = getattr(_ITEM_DATA_ROLE, "DecorationRole")
USER_ROLE = getattr(_ITEM_DATA_ROLE, "UserRole")
_ORIENTATION = getattr(Qt, "Orientation", Qt)
HORIZONTAL = getattr(_ORIENTATION, "Horizontal")
_SELECTION_BEHAVIOR = getattr(QAbstractItemView, "SelectionBehavior", QAbstractItemView)
SELECT_ROWS = getattr(_SELECTION_BEHAVIOR, "SelectRows")
_SELECTION_MODE = getattr(QAbstractItemView, "SelectionMode", QAbstractItemView)
EXTENDED_SELECTION = getattr(_SELECTION_MODE, "ExtendedSelection")
_SORT_ORDER = getattr(Qt, "SortOrder", Qt)
ASCENDING_ORDER = getattr(_SORT_ORDER, "AscendingOrder")
DESCENDING_ORDER = getattr(_SORT_ORDER, "DescendingOrder")
_FORM_GROWTH = getattr(QFormLayout, "FieldGrowthPolicy", QFormLayout)
FORM_ALL_NON_FIXED = getattr(_FORM_GROWTH, "AllNonFixedFieldsGrow", None)
_FORM_WRAP = getattr(QFormLayout, "RowWrapPolicy", QFormLayout)
FORM_DONT_WRAP = getattr(_FORM_WRAP, "DontWrapRows", None)
_SIZE_POLICY = getattr(QSizePolicy, "Policy", QSizePolicy)
SIZE_POLICY_EXPANDING = getattr(_SIZE_POLICY, "Expanding")
SIZE_POLICY_MINIMUM_EXPANDING = getattr(_SIZE_POLICY, "MinimumExpanding")
_EDIT_TRIGGER = getattr(QAbstractItemView, "EditTrigger", QAbstractItemView)
_EDIT_CURRENT_CHANGED = getattr(_EDIT_TRIGGER, "CurrentChanged")
_EDIT_SELECTED_CLICKED = getattr(_EDIT_TRIGGER, "SelectedClicked")
_EDIT_DOUBLE_CLICKED = getattr(_EDIT_TRIGGER, "DoubleClicked")
_EDIT_KEY_PRESSED = getattr(_EDIT_TRIGGER, "EditKeyPressed")
EDIT_TRIGGERS_SINGLE_CLICK = (
    _EDIT_CURRENT_CHANGED | _EDIT_SELECTED_CLICKED | _EDIT_DOUBLE_CLICKED | _EDIT_KEY_PRESSED
)
_TEXT_ELIDE = getattr(Qt, "TextElideMode", Qt)
ELIDE_MIDDLE = getattr(_TEXT_ELIDE, "ElideMiddle")
_STYLE_CONTROL = getattr(QStyle, "ControlElement", QStyle)
STYLE_CE_COMBOBOX = getattr(_STYLE_CONTROL, "CE_ComboBox")
_STYLE_PRIMITIVE = getattr(QStyle, "PrimitiveElement", QStyle)
STYLE_PE_INDICATOR_ARROW_DOWN = getattr(_STYLE_PRIMITIVE, "PE_IndicatorArrowDown")

__all__ = [
    "QT_NAME", "QDialog", "QVBoxLayout", "QHBoxLayout", "QFormLayout", "QGridLayout",
    "QLabel", "QLineEdit", "QPushButton", "QPlainTextEdit", "QFileDialog", "QFrame",
    "QMessageBox", "QCheckBox", "QProgressBar", "QProgressDialog", "QComboBox",
    "QSpinBox", "QTabWidget", "QWidget", "QListWidget", "QListWidgetItem",
    "QTextBrowser", "QToolBar", "QToolButton", "QMenu", "QSizePolicy", "QStyle", "QScrollArea",
    "QTableView", "QSplitter", "QStyledItemDelegate", "QHeaderView", "QAbstractItemView",
    "Qt", "QThread", "pyqtSignal", "QObject", "QWaitCondition", "QMutex", "QTimer",
    "QAbstractTableModel", "QSortFilterProxyModel", "QModelIndex", "QSettings",
    "QDragEnterEvent", "QDropEvent", "QIcon", "QAction",
    "ALIGN_RIGHT", "ALIGN_LEFT", "ALIGN_TOP", "TEXT_SELECTABLE_BY_MOUSE",
    "WINDOW_MODAL", "TOOL_BUTTON_TEXT_BESIDE_ICON", "TOOL_BUTTON_MENU_BUTTON_POPUP",
    "WINDOW_FLAG_CLOSE", "DISPLAY_ROLE", "EDIT_ROLE", "TOOLTIP_ROLE", "DECORATION_ROLE",
    "USER_ROLE", "HORIZONTAL", "SELECT_ROWS", "EXTENDED_SELECTION", "ASCENDING_ORDER",
    "DESCENDING_ORDER", "FORM_ALL_NON_FIXED", "FORM_DONT_WRAP",
    "SIZE_POLICY_EXPANDING", "SIZE_POLICY_MINIMUM_EXPANDING",
    "QStyleOptionComboBox", "EDIT_TRIGGERS_SINGLE_CLICK", "ELIDE_MIDDLE",
    "STYLE_CE_COMBOBOX", "STYLE_PE_INDICATOR_ARROW_DOWN",
]
