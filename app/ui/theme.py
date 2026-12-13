"""统一视觉主题：浅色 / 深色两套配色，集中管理控件样式。

页面只引用模块里的颜色与 QSS 常量，切主题时由 set_mode() 统一替换，
因此必须在创建页面之前调用（目前由 main.py 在启动时按设置应用）。
"""
from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QWidget

_LIGHT = {
    "BG": "#f4f6fb",
    "SURFACE": "#ffffff",
    "BORDER": "#e6eaf2",
    "TEXT": "#0f172a",
    "MUTED": "#6b7280",
    "PRIMARY": "#4f46e5",
    "PRIMARY_HOVER": "#4338ca",
    "PRIMARY_SOFT": "#eef2ff",
    "DANGER": "#dc2626",
    "SUCCESS": "#16a34a",
    "HOVER": "#f8fafc",
    "INPUT_BORDER": "#dfe4ee",
    "HEADER_BG": "#f1f5f9",
    "HEADER_TEXT": "#475569",
    "ALT_ROW": "#fafbfd",
}

_DARK = {
    "BG": "#0b1220",
    "SURFACE": "#131c2e",
    "BORDER": "#243049",
    "TEXT": "#e5e7eb",
    "MUTED": "#93a1b5",
    "PRIMARY": "#6366f1",
    "PRIMARY_HOVER": "#818cf8",
    "PRIMARY_SOFT": "#1e2a47",
    "DANGER": "#f87171",
    "SUCCESS": "#34d399",
    "HOVER": "#1a2438",
    "INPUT_BORDER": "#2b3a57",
    "HEADER_BG": "#172033",
    "HEADER_TEXT": "#b6c2d6",
    "ALT_ROW": "#16203a",
}

# 兼容旧代码的默认值（浅色），set_mode 会整体替换
BG = _LIGHT["BG"]
SURFACE = _LIGHT["SURFACE"]
BORDER = _LIGHT["BORDER"]
TEXT = _LIGHT["TEXT"]
MUTED = _LIGHT["MUTED"]
PRIMARY = _LIGHT["PRIMARY"]
PRIMARY_HOVER = _LIGHT["PRIMARY_HOVER"]
PRIMARY_SOFT = _LIGHT["PRIMARY_SOFT"]
DANGER = _LIGHT["DANGER"]
SUCCESS = _LIGHT["SUCCESS"]

MODE = "light"
QSS = ""
PAGE_TITLE_QSS = ""
MUTED_QSS = ""
CARD_TITLE_QSS = ""


def _build_qss(p: dict) -> str:
    return f"""
QWidget {{ color: {p['TEXT']}; font-size: 13px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif; }}
QMainWindow, QDialog {{ background: {p['BG']}; }}
QWidget#content {{ background: {p['BG']}; }}

QWidget#sidebar {{ background: {p['SURFACE']}; border-right: 1px solid {p['BORDER']}; }}
QLabel#brand {{ font-size: 16px; font-weight: 700; color: {p['TEXT']}; }}
QLabel#brandSub {{ font-size: 11px; color: {p['MUTED']}; }}
QLabel#version {{ font-size: 11px; color: {p['MUTED']}; }}

QListWidget#nav {{ background: transparent; border: none; outline: none; }}
QListWidget#nav::item {{
    height: 38px; padding-left: 16px; margin: 2px 10px;
    border-radius: 8px; color: {p['MUTED']};
}}
QListWidget#nav::item:hover {{ background: {p['HOVER']}; color: {p['TEXT']}; }}
QListWidget#nav::item:selected {{ background: {p['PRIMARY_SOFT']}; color: {p['PRIMARY_HOVER']}; font-weight: 600; }}

QFrame#card, QFrame#statCard {{
    background: {p['SURFACE']}; border: 1px solid {p['BORDER']}; border-radius: 14px;
}}

QPushButton {{
    background: {p['SURFACE']}; border: 1px solid {p['INPUT_BORDER']}; border-radius: 8px;
    padding: 6px 14px; color: {p['TEXT']};
}}
QPushButton:hover {{ background: {p['HOVER']}; border-color: {p['PRIMARY']}; }}
QPushButton:pressed {{ background: {p['PRIMARY_SOFT']}; }}
QPushButton:disabled {{ color: {p['MUTED']}; background: {p['HOVER']}; border-color: {p['BORDER']}; }}
QPushButton[variant="primary"] {{
    background: {p['PRIMARY']}; border: 1px solid {p['PRIMARY']}; color: #ffffff; font-weight: 600;
}}
QPushButton[variant="primary"]:hover {{ background: {p['PRIMARY_HOVER']}; border-color: {p['PRIMARY_HOVER']}; }}
QPushButton[variant="primary"]:pressed {{ background: {p['PRIMARY_HOVER']}; }}
QPushButton[variant="primary"]:disabled {{
    background: {p['PRIMARY_SOFT']}; border-color: {p['PRIMARY_SOFT']}; color: {p['MUTED']};
}}
QPushButton[variant="danger"] {{ color: {p['DANGER']}; border-color: {p['DANGER']}; }}
QPushButton[variant="danger"]:hover {{ background: {p['PRIMARY_SOFT']}; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {p['SURFACE']}; border: 1px solid {p['INPUT_BORDER']}; border-radius: 8px;
    padding: 5px 8px; selection-background-color: {p['PRIMARY']}; selection-color: #ffffff;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {p['PRIMARY']}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border; subcontrol-position: top right; width: 18px;
    border: none; border-left: 1px solid {p['BORDER']}; background: transparent;
    border-top-right-radius: 8px;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; subcontrol-position: bottom right; width: 18px;
    border: none; border-left: 1px solid {p['BORDER']}; background: transparent;
    border-bottom-right-radius: 8px;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background: {p['HOVER']};
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow,
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ width: 7px; height: 7px; }}
QComboBox QAbstractItemView {{
    background: {p['SURFACE']}; border: 1px solid {p['BORDER']}; border-radius: 8px;
    padding: 4px; selection-background-color: {p['PRIMARY_SOFT']}; color: {p['TEXT']};
}}

QTableWidget {{
    background: {p['SURFACE']}; alternate-background-color: {p['ALT_ROW']};
    border: 1px solid {p['BORDER']}; border-radius: 12px;
    gridline-color: transparent; selection-background-color: {p['PRIMARY_SOFT']};
    selection-color: {p['TEXT']};
}}
QTableWidget::item {{ padding: 6px 8px; }}
QHeaderView::section {{
    background: {p['HEADER_BG']}; color: {p['HEADER_TEXT']}; padding: 9px 8px; border: none;
    border-bottom: 1px solid {p['BORDER']}; font-weight: 600;
}}
QTableCornerButton::section {{ background: {p['HEADER_BG']}; border: none; }}

QListWidget {{
    background: {p['SURFACE']}; border: 1px solid {p['BORDER']}; border-radius: 12px;
    padding: 6px; outline: none;
}}
QListWidget::item {{ padding: 8px 10px; border-radius: 8px; }}
QListWidget::item:hover {{ background: {p['HOVER']}; }}
QListWidget::item:selected {{ background: {p['PRIMARY_SOFT']}; color: {p['TEXT']}; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p['BORDER']}; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {p['MUTED']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p['BORDER']}; border-radius: 5px; min-width: 30px; }}
QScrollBar::handle:horizontal:hover {{ background: {p['MUTED']}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

QCheckBox {{ spacing: 8px; }}
QProgressBar {{
    background: {p['HOVER']}; border: none; border-radius: 6px; height: 12px;
    text-align: center; color: {p['MUTED']};
}}
QProgressBar::chunk {{ background: {p['PRIMARY']}; border-radius: 6px; }}
QToolTip {{
    background: #111827; color: #ffffff; border: none; padding: 6px 8px;
    border-radius: 6px;
}}
QMenu {{ background: {p['SURFACE']}; border: 1px solid {p['BORDER']}; border-radius: 8px; padding: 6px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {p['PRIMARY_SOFT']}; color: {p['TEXT']}; }}
QSplitter::handle {{ background: {p['BG']}; width: 8px; }}
"""


def set_mode(mode: str) -> None:
    """切换主题（需在创建页面之前调用才完全生效）。"""
    global MODE, BG, SURFACE, BORDER, TEXT, MUTED, PRIMARY, PRIMARY_HOVER
    global PRIMARY_SOFT, DANGER, SUCCESS, QSS, PAGE_TITLE_QSS, MUTED_QSS, CARD_TITLE_QSS
    palette = _DARK if str(mode).lower() == "dark" else _LIGHT
    MODE = "dark" if palette is _DARK else "light"
    BG = palette["BG"]
    SURFACE = palette["SURFACE"]
    BORDER = palette["BORDER"]
    TEXT = palette["TEXT"]
    MUTED = palette["MUTED"]
    PRIMARY = palette["PRIMARY"]
    PRIMARY_HOVER = palette["PRIMARY_HOVER"]
    PRIMARY_SOFT = palette["PRIMARY_SOFT"]
    DANGER = palette["DANGER"]
    SUCCESS = palette["SUCCESS"]
    PAGE_TITLE_QSS = f"font-size:22px;font-weight:700;color:{TEXT};"
    MUTED_QSS = f"color:{MUTED};"
    CARD_TITLE_QSS = f"font-size:13px;font-weight:700;color:{TEXT};"
    QSS = _build_qss(palette)


def apply_font() -> None:
    """把应用默认字体固定为中文友好的雅黑，避免 QSS 字体在部分系统上不生效。"""
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return
    font = app.font()
    font.setFamily("Microsoft YaHei UI")
    font.setPointSize(9)
    app.setFont(font)


def apply(widget: QWidget) -> None:
    """把主题挂到窗口上（子控件自动继承）。"""
    apply_font()
    widget.setStyleSheet(QSS)


def set_variant(button, variant: str) -> None:
    """给按钮设置强调级别：primary / danger / 空字符串为普通。"""
    button.setProperty("variant", variant)
    button.style().unpolish(button)
    button.style().polish(button)


def add_shadow(widget: QWidget, blur: int = 28, dy: int = 6, alpha: int = 22) -> None:
    """给卡片加一层很淡的投影，避免纯描边显得扁平。"""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, dy)
    effect.setColor(QColor(0, 0, 0, alpha if MODE == "dark" else alpha))
    widget.setGraphicsEffect(effect)


def qcolor(hex_text: str, alpha: int | None = None) -> QColor:
    """取主题色为 QColor（可带透明度）。"""
    color = QColor(hex_text)
    if alpha is not None:
        color.setAlpha(alpha)
    return color


set_mode("light")
