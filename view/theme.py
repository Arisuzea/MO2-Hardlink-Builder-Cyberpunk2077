"""Style plugin controls using the host Qt palette and readable accent colors."""

# role -> (colour on a light background, colour on a dark background)
_ACCENTS = {
    "muted":   ("#5F6368", "#AAAAAA"),
    "success": ("#2E7D32", "#81C784"),
    "error":   ("#C62828", "#EF5350"),
    "warning": ("#B45309", "#FFB74D"),
    "info":    ("#1565C0", "#64B5F6"),
}

# Colour of the item that is selected in a list. White text is readable on it in both themes.
SELECTION_BG = "#673AB7"

_DISABLED_LIGHT = ("#C8C8C8", "#8A8A8A")   # background, text
_DISABLED_DARK = ("#555555", "#999999")


def is_dark(widget) -> bool:
    """True if the widget's palette has a dark window background."""
    try:
        return widget.palette().window().color().lightness() < 128
    except Exception:
        return False


def accent(widget, role: str) -> str:
    """Hex colour for 'muted' | 'success' | 'error' | 'warning' | 'info', readable on the theme."""
    light, dark = _ACCENTS[role]
    return dark if is_dark(widget) else light


def text_color(widget) -> str:
    """The palette's normal text colour as hex (for places that need a literal colour, e.g. HTML)."""
    try:
        return widget.palette().text().color().name()
    except Exception:
        return "#000000"


def button_style(widget, bg: str, hover: str, *, height: int = None, padding_x: int = 12,
                 padding_y: int = 4, font_px: int = None, bold: bool = True, radius: int = 4) -> str:
    """Stylesheet for a coloured QPushButton: normal, hover and disabled states."""
    dis_bg, dis_fg = _DISABLED_DARK if is_dark(widget) else _DISABLED_LIGHT
    base = [
        f"background-color: {bg}", "color: white", "border: none", f"border-radius: {radius}px",
    ]
    if height:
        base += [f"height: {height}px", f"padding: 0 {padding_x}px"]
    else:
        base += [f"padding: {padding_y}px {padding_x}px"]
    if font_px:
        base.append(f"font-size: {font_px}px")
    if bold:
        base.append("font-weight: bold")
    return (
        "QPushButton { " + "; ".join(base) + "; } "
        f"QPushButton:hover {{ background-color: {hover}; }} "
        f"QPushButton:disabled {{ background-color: {dis_bg}; color: {dis_fg}; }}"
    )


def list_style(widget, item_padding: int = 8, item_text: str = None) -> str:
    """Stylesheet for a QListWidget: palette background and text, purple selection."""
    item_color = f" color: {item_text};" if item_text else ""
    return (
        "QListWidget { border: 1px solid palette(mid); border-radius: 4px; padding: 5px; } "
        f"QListWidget::item {{ padding: {item_padding}px; border-bottom: 1px solid palette(midlight);"
        f"{item_color} }} "
        f"QListWidget::item:selected {{ background-color: {SELECTION_BG}; color: white; }} "
        "QListWidget::item:hover:!selected { background-color: palette(alternate-base); }"
    )


def progress_style() -> str:
    """Stylesheet for a QProgressBar: palette track and text, green fill."""
    return (
        "QProgressBar { border: 1px solid palette(mid); border-radius: 5px; text-align: center; "
        "height: 12px; background: palette(base); font-size: 10px; } "
        "QProgressBar::chunk { background-color: #388E3C; border-radius: 4px; }"
    )


def console_style(padding: int = 0) -> str:
    """Stylesheet for a read-only text console: palette colours, monospace font, thin border."""
    return (
        "QPlainTextEdit, QTextBrowser { font-family: 'Consolas', monospace; "
        f"border: 1px solid palette(mid); border-radius: 4px; padding: {padding}px; }}"
    )
