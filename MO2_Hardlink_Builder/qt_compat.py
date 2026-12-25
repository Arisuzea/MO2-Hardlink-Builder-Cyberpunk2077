"""Expose the same Qt imports through PySide6, PyQt6, or PyQt5 in that order."""

try:
    from PySide6.QtWidgets import (
        QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QLabel,
        QLineEdit, QPushButton, QPlainTextEdit, QFileDialog, QFrame,
        QMessageBox, QCheckBox, QProgressBar, QProgressDialog, QComboBox,
        QSpinBox, QTabWidget, QWidget, QListWidget, QListWidgetItem,
        QTextBrowser, QToolBar, QToolButton, QMenu, QSizePolicy, QStyle,
        QScrollArea, QTableView, QSplitter, QStyledItemDelegate, QHeaderView,
        QAbstractItemView, QStyleOptionComboBox, QToolTip, QApplication,
    )
    from PySide6.QtCore import (
        Qt, QThread, Signal as pyqtSignal, QObject, QWaitCondition, QMutex, QTimer,
        QAbstractTableModel, QSortFilterProxyModel, QModelIndex, QSettings,
        QSize, QEvent,
    )
    from PySide6.QtGui import (
        QDragEnterEvent, QDropEvent, QIcon, QAction, QPixmap, QPainter, QColor, QPalette,
    )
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
            QAbstractItemView, QStyleOptionComboBox, QToolTip, QApplication,
        )
        from PyQt6.QtCore import (
            Qt, QThread, pyqtSignal, QObject, QWaitCondition, QMutex, QTimer,
            QAbstractTableModel, QSortFilterProxyModel, QModelIndex, QSettings,
            QSize, QEvent,
        )
        from PyQt6.QtGui import (
            QDragEnterEvent, QDropEvent, QIcon, QAction, QPixmap, QPainter, QColor, QPalette,
        )
        QT_NAME = "PyQt6"
    except ImportError:
        from PyQt5.QtWidgets import (
            QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QLabel,
            QLineEdit, QPushButton, QPlainTextEdit, QFileDialog, QFrame,
            QMessageBox, QCheckBox, QProgressBar, QProgressDialog, QComboBox,
            QSpinBox, QTabWidget, QWidget, QListWidget, QListWidgetItem,
            QTextBrowser, QToolBar, QToolButton, QMenu, QSizePolicy, QStyle,
            QAction, QScrollArea, QTableView, QSplitter, QStyledItemDelegate,
            QHeaderView, QAbstractItemView, QStyleOptionComboBox, QToolTip, QApplication,
        )
        from PyQt5.QtCore import (
            Qt, QThread, pyqtSignal, QObject, QWaitCondition, QMutex, QTimer,
            QAbstractTableModel, QSortFilterProxyModel, QModelIndex, QSettings,
            QSize, QEvent,
        )
        from PyQt5.QtGui import (
            QDragEnterEvent, QDropEvent, QIcon, QPixmap, QPainter, QColor, QPalette,
        )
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


def _enum_value(owner, enum_name, member, default=None):
    enum = getattr(owner, enum_name, None) if enum_name else None
    if enum is not None:
        value = getattr(enum, member, None)
        if value is not None:
            return value
    value = getattr(owner, member, None)
    if value is not None:
        return value
    return default
_ORIENTATION = getattr(Qt, "Orientation", Qt)
HORIZONTAL = getattr(_ORIENTATION, "Horizontal")
_SELECTION_BEHAVIOR = getattr(QAbstractItemView, "SelectionBehavior", QAbstractItemView)
SELECT_ROWS = getattr(_SELECTION_BEHAVIOR, "SelectRows")
_SELECTION_MODE = getattr(QAbstractItemView, "SelectionMode", QAbstractItemView)
EXTENDED_SELECTION = getattr(_SELECTION_MODE, "ExtendedSelection")
NO_SELECTION = _enum_value(QAbstractItemView, "SelectionMode", "NoSelection", 0)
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
_EDIT_CURRENT_CHANGED = _enum_value(QAbstractItemView, "EditTrigger", "CurrentChanged", 0)
_EDIT_SELECTED_CLICKED = _enum_value(QAbstractItemView, "EditTrigger", "SelectedClicked", 0)
_EDIT_DOUBLE_CLICKED = _enum_value(QAbstractItemView, "EditTrigger", "DoubleClicked", 0)
_EDIT_KEY_PRESSED = _enum_value(QAbstractItemView, "EditTrigger", "EditKeyPressed", 0)
WINDOW_MAXIMIZED = _enum_value(Qt, "WindowState", "WindowMaximized", 0x2)
EDIT_TRIGGERS_SINGLE_CLICK = (
    _EDIT_CURRENT_CHANGED | _EDIT_SELECTED_CLICKED | _EDIT_DOUBLE_CLICKED | _EDIT_KEY_PRESSED
)
NO_EDIT_TRIGGERS = _enum_value(QAbstractItemView, "EditTrigger", "NoEditTriggers", 0)
ELIDE_MIDDLE = _enum_value(Qt, "TextElideMode", "ElideMiddle", 3)
STYLE_CE_COMBOBOX = _enum_value(QStyle, "ControlElement", "CE_ComboBox", None)
STYLE_CC_COMBOBOX = _enum_value(QStyle, "ComplexControl", "CC_ComboBox", None)
STYLE_PE_INDICATOR_ARROW_DOWN = _enum_value(QStyle, "PrimitiveElement", "PE_IndicatorArrowDown", None)
PM_FOCUS_FRAME_HMARGIN = _enum_value(QStyle, "PixelMetric", "PM_FocusFrameHMargin", None)
EVENT_STYLE_CHANGE = _enum_value(QEvent, "Type", "StyleChange", None)
PALETTE_ACTIVE_GROUP = _enum_value(QPalette, "ColorGroup", "Active", None)
PALETTE_BUTTON_TEXT = _enum_value(QPalette, "ColorRole", "ButtonText", None)
PALETTE_WINDOW_TEXT = _enum_value(QPalette, "ColorRole", "WindowText", None)
COMPOSITION_SOURCE_IN = _enum_value(
    QPainter, "CompositionMode", "CompositionMode_SourceIn", None
)

__all__ = [
    "QT_NAME", "QDialog", "QVBoxLayout", "QHBoxLayout", "QFormLayout", "QGridLayout",
    "QLabel", "QLineEdit", "QPushButton", "QPlainTextEdit", "QFileDialog", "QFrame",
    "QMessageBox", "QCheckBox", "QProgressBar", "QProgressDialog", "QComboBox",
    "QSpinBox", "QTabWidget", "QWidget", "QListWidget", "QListWidgetItem",
    "QTextBrowser", "QToolBar", "QToolButton", "QMenu", "QSizePolicy", "QStyle", "QScrollArea",
    "QTableView", "QSplitter", "QStyledItemDelegate", "QHeaderView", "QAbstractItemView", "QToolTip",
    "QApplication",
    "Qt", "QThread", "pyqtSignal", "QObject", "QWaitCondition", "QMutex", "QTimer",
    "QAbstractTableModel", "QSortFilterProxyModel", "QModelIndex", "QSettings", "QSize", "QEvent",
    "QDragEnterEvent", "QDropEvent", "QIcon", "QAction", "QPixmap", "QPainter", "QColor", "QPalette",
    "ALIGN_RIGHT", "ALIGN_LEFT", "ALIGN_TOP", "TEXT_SELECTABLE_BY_MOUSE",
    "WINDOW_MODAL", "TOOL_BUTTON_TEXT_BESIDE_ICON", "TOOL_BUTTON_MENU_BUTTON_POPUP",
    "WINDOW_FLAG_CLOSE", "WINDOW_MAXIMIZED", "DISPLAY_ROLE", "EDIT_ROLE", "TOOLTIP_ROLE", "DECORATION_ROLE",
    "USER_ROLE", "HORIZONTAL", "SELECT_ROWS", "EXTENDED_SELECTION", "NO_SELECTION", "ASCENDING_ORDER",
    "DESCENDING_ORDER", "FORM_ALL_NON_FIXED", "FORM_DONT_WRAP",
    "SIZE_POLICY_EXPANDING", "SIZE_POLICY_MINIMUM_EXPANDING",
    "QStyleOptionComboBox", "EDIT_TRIGGERS_SINGLE_CLICK", "NO_EDIT_TRIGGERS", "ELIDE_MIDDLE",
    "STYLE_CE_COMBOBOX", "STYLE_CC_COMBOBOX", "STYLE_PE_INDICATOR_ARROW_DOWN", "PM_FOCUS_FRAME_HMARGIN",
    "EVENT_STYLE_CHANGE", "PALETTE_ACTIVE_GROUP", "PALETTE_BUTTON_TEXT", "PALETTE_WINDOW_TEXT", "COMPOSITION_SOURCE_IN",
]
