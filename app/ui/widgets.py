"""通用界面控件：状态文案、表格、忙碌提示。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QApplication, QDialog, QLabel, QTableWidget, QVBoxLayout,
)

STATUS_TEXT = {
    "online": "正常连接",
    "connecting": "正在连接",
    "reconnecting": "正在重连",
    "offline": "已断开",
    "disconnected": "已断开",
    "auth_required": "登录失效",
    "verification_needed": "需要重新验证",
    "stopped": "已停止",
    "error": "异常",
    "banned": "已封禁",
}

CONNECT_STATE_TEXT = {
    "online": "在线",
    "connected": "已连接",
    "connecting": "连接中",
    "reconnecting": "重连中",
    "disconnected": "未连接",
    "offline": "未连接",
    "": "未连接",
}

PEER_TYPE_TEXT = {
    "user": "私聊",
    "group": "群组",
    "channel": "频道",
}

AUTH_STATE_TEXT = {
    "": "未登录",
    "awaiting_code": "等待验证码",
    "awaiting_password": "等待两步验证密码",
    "awaiting_qr": "等待扫码",
    "logged_in": "已登录",
}

TASK_STATUS_TEXT = {
    "draft": "草稿",
    "running": "运行中",
    "paused": "已暂停",
    "finished": "已完成",
    "stopped": "已终止",
    "failed": "失败",
}

RECORD_STATUS_TEXT = {
    "success": "成功",
    "failed": "失败",
    "skipped": "跳过",
}


def account_label(acc: dict | None) -> str:
    if not acc:
        return "未知账号"
    return acc.get("label") or acc.get("first_name") or acc.get("phone") or f"账号{acc.get('id')}"


def mask_phone(phone: str) -> str:
    """手机号脱敏：保留前缀与后 4 位，中间用 * 代替。"""
    text = str(phone or "")
    if len(text) <= 4:
        return text
    if text.startswith("+"):
        return text[:4] + "*" * max(0, len(text) - 8) + text[-4:]
    return text[:3] + "*" * max(0, len(text) - 7) + text[-4:]


def human_size(size: int | float) -> str:
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def short_time(text: str) -> str:
    """列表里显示短时间：今天只显示时分，其他显示月-日。"""
    from datetime import datetime
    raw = str(text or "")
    try:
        dt = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return raw
    now = datetime.now()
    if dt.date() == now.date():
        return dt.strftime("%H:%M")
    if dt.year == now.year:
        return dt.strftime("%m-%d %H:%M")
    return dt.strftime("%Y-%m-%d")


class BusyDialog(QDialog):
    """不可取消的忙碌提示（网络操作期间显示）。"""

    def __init__(self, parent, text="正在处理，请稍候…"):
        super().__init__(parent)
        self.setWindowTitle("请稍候")
        self.setModal(True)
        layout = QVBoxLayout(self)
        label = QLabel(text)
        label.setWordWrap(True)
        layout.addWidget(label)
        self.setMinimumWidth(320)

    def closeEvent(self, event):
        # 处理中禁止手动关闭，由回调统一关闭
        event.ignore()


def run_busy(parent, backend, fn, on_result):
    """显示忙碌框并在工作线程执行 fn，回调签名 (result, error)。"""
    dlg = BusyDialog(parent)

    def done(result, error):
        dlg.accept()
        dlg.deleteLater()
        on_result(result, error)

    backend.run_bg(fn, done)
    dlg.exec()


def make_table(headers: list[str]) -> QTableWidget:
    from PySide6.QtWidgets import QAbstractItemView, QHeaderView
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(36)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.horizontalHeader().setStretchLastSection(True)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    return table


def fill_table(table: QTableWidget, rows: list[list[str]]):
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        from PySide6.QtWidgets import QTableWidgetItem
        for c, text in enumerate(row):
            table.setItem(r, c, QTableWidgetItem(str(text)))


def selected_row(table: QTableWidget) -> int:
    rows = table.selectionModel().selectedRows()
    if rows:
        return rows[0].row()
    return table.currentRow()


def process_events():
    QApplication.processEvents()