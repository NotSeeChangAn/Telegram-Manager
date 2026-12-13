"""账号管理：添加、手机号/二维码登录、两步验证、分组、批量启停与状态查看。"""
from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..paths import session_path
from . import theme
from .widgets import (
    AUTH_STATE_TEXT, CONNECT_STATE_TEXT, STATUS_TEXT, account_label,
    mask_phone, run_busy, selected_row,
)


class AddAccountDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("添加账号")
        form = QFormLayout(self)
        self.phone = QLineEdit()
        self.phone.setPlaceholderText("国际格式，如 +8613800138000")
        self.label = QLineEdit()
        self.label.setPlaceholderText("可选，便于识别的备注名")
        self.group = QLineEdit()
        self.group.setPlaceholderText("可选，如：主力号 / 备用号")
        form.addRow("手机号：", self.phone)
        form.addRow("备注名：", self.label)
        form.addRow("分组：", self.group)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._check)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _check(self):
        phone = self.phone.text().strip().replace(" ", "").replace("-", "")
        if not phone.startswith("+"):
            phone = "+" + phone
        if not phone[1:].isdigit() or len(phone) < 8:
            QMessageBox.warning(self, "提示", "请输入正确的国际格式手机号（以 + 开头）。")
            return
        self.phone.setText(phone)
        self.accept()


def _qr_pixmap(url: str, size: int = 300) -> QPixmap:
    """把 tg://login?token=... 渲染成二维码图片（qrcode 生成矩阵，Qt 绘制）。"""
    import qrcode

    qr = qrcode.QRCode(border=2, box_size=8,
                       error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    pix = QPixmap(size, size)
    pix.fill(QColor("#ffffff"))
    painter = QPainter(pix)
    cell = size / n
    painter.setBrush(QColor("#111827"))
    painter.setPen(Qt.NoPen)
    for y in range(n):
        for x in range(n):
            if matrix[y][x]:
                painter.drawRect(int(x * cell), int(y * cell),
                                 max(1, int(cell + 1)), max(1, int(cell + 1)))
    painter.end()
    return pix


class QrLoginDialog(QDialog):
    """二维码登录：显示二维码，自动刷新令牌，支持两步验证。"""

    def __init__(self, parent, backend, account):
        super().__init__(parent)
        self.backend = backend
        self.account = account
        self.aid = account["id"]
        self.mgr = backend.mgr
        self.closed = False
        self._busy = False
        self.setWindowTitle(f"二维码登录 - {account_label(account)}")
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        self.qr_label = QLabel("正在获取二维码…")
        self.qr_label.setAlignment(Qt.AlignCenter)
        self.qr_label.setFixedSize(320, 320)
        self.qr_label.setStyleSheet(
            "background:#ffffff;border:1px solid #e6eaf2;border-radius:12px;")
        lay.addWidget(self.qr_label)
        self.hint = QLabel(
            "手机 Telegram：设置 → 设备 → 扫描二维码登录。\n二维码约 25 秒自动刷新，请保持窗口打开。")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        lay.addWidget(self.hint)
        row = QHBoxLayout()
        self.btn_retry = QPushButton("刷新二维码")
        self.btn_close = QPushButton("取消")
        row.addStretch(1)
        row.addWidget(self.btn_retry)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        self.btn_retry.clicked.connect(lambda: self._start(first=True))
        self.btn_close.clicked.connect(self.reject)
        self.setMinimumWidth(360)
        QTimer.singleShot(0, lambda: self._start(first=True))

    def closeEvent(self, event):
        self.closed = True
        event.accept()

    def _start(self, first: bool = False):
        if self.closed or self._busy:
            return
        self._busy = True
        self.btn_retry.setEnabled(False)
        mgr = self.mgr
        aid = self.aid

        def work():
            h = mgr.get_handle(aid)
            if first:
                url = mgr.run(h.qr_start(), 90)
            else:
                url = mgr.run(h.qr_recreate(), 90)
            return url

        def done(result, error):
            self._busy = False
            self.btn_retry.setEnabled(True)
            if self.closed:
                return
            if error is not None:
                self.qr_label.setText(f"获取二维码失败\n{error}")
                return
            if not result:
                self.accept()
                return
            self.qr_label.setPixmap(_qr_pixmap(result))
            self._wait()

        self.backend.run_bg(work, done)

    def _wait(self):
        if self.closed:
            return
        mgr = self.mgr
        aid = self.aid

        def work():
            return mgr.run(mgr.get_handle(aid).qr_wait(25), 40)

        def done(result, error):
            if self.closed:
                return
            if error is not None:
                self.hint.setText(f"等待扫码出错：{error}。点“刷新二维码”重试。")
                return
            if result == "ok":
                self._finish()
            elif result == "password":
                self._ask_password()
            else:
                self._start(first=False)

        self.backend.run_bg(work, done)

    def _ask_password(self):
        pwd, ok = QInputDialog.getText(
            self, "两步验证", "该账号开启了两步验证，请输入密码：", QLineEdit.Password)
        if not ok or not pwd:
            self.reject()
            return
        mgr = self.mgr
        aid = self.aid

        def work():
            return mgr.run(mgr.get_handle(aid).qr_password(pwd), 90)

        def done(result, error):
            if error is not None:
                QMessageBox.warning(self, "登录失败", f"两步验证失败：{error}")
                self._start(first=False)
                return
            self._finish()

        self.backend.run_bg(work, done)

    def _finish(self):
        mark_logged_in(self.backend, self.aid)
        self.hint.setText("登录成功")
        QMessageBox.information(self, "登录成功", "二维码登录成功，账号已在线。")
        self.accept()


def mark_logged_in(backend, aid: int, start_watchdog: bool = True):
    """登录成功后的统一收尾：写库、启动看门狗、记录日志。"""
    h = backend.mgr.get_handle(aid)
    me = h.me or {}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    backend.db.update_account(
        aid, status="online", client_state="connected",
        auth_state="logged_in", tg_user_id=me.get("id"),
        username=me.get("username", ""), first_name=me.get("first_name", ""),
        last_error="", last_connect_at=now, last_login=now)
    if start_watchdog:
        h.start_watchdog()
    backend.db.add_conn_event(aid, "connected", "登录成功并建立连接")
    backend.log("info", "账号", f"账号 {aid} 登录成功")


class LoginPage(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        self.accounts: list[dict] = []
        self.account_ids: list[int] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("账号管理")
        title.setStyleSheet(theme.PAGE_TITLE_QSS)
        subtitle = QLabel("添加、分组与登录 Telegram 账号，每个账号使用独立 Session")
        subtitle.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        root.addLayout(titles)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索备注 / 手机号 / 用户名")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(260)
        self.group_filter = QComboBox()
        self.group_filter.setMinimumWidth(140)
        filter_row.addWidget(self.search)
        filter_row.addWidget(self.group_filter)
        filter_row.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        filter_row.addWidget(self.count_label)
        root.addLayout(filter_row)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.btn_add = QPushButton("添加账号")
        theme.set_variant(self.btn_add, "primary")
        self.btn_login = QPushButton("验证码登录")
        self.btn_qr = QPushButton("二维码登录")
        self.btn_reconnect = QPushButton("重新连接")
        self.btn_refresh = QPushButton("刷新状态")
        self.btn_group = QPushButton("设置分组")
        self.btn_logout = QPushButton("退出登录")
        self.btn_delete = QPushButton("删除账号")
        for b in (self.btn_add, self.btn_login, self.btn_qr, self.btn_reconnect,
                  self.btn_refresh, self.btn_group, self.btn_logout, self.btn_delete):
            btns.addWidget(b)
        btns.addStretch(1)
        root.addLayout(btns)

        batch = QHBoxLayout()
        batch.setSpacing(8)
        self.btn_start_sel = QPushButton("批量启动选中")
        self.btn_stop_sel = QPushButton("批量停止选中")
        self.btn_start_all = QPushButton("启动全部已登录")
        self.btn_stop_all = QPushButton("停止全部")
        self.btn_clear_count = QPushButton("清零已发送次数")
        for b in (self.btn_start_sel, self.btn_stop_sel, self.btn_start_all,
                  self.btn_stop_all, self.btn_clear_count):
            batch.addWidget(b)
        batch.addStretch(1)
        root.addLayout(batch)

        self.table = self._make_table()
        root.addWidget(self.table, 1)

        tip = QLabel(
            "勾选行首复选框可批量启停；每个账号使用独立 Session，登录必须由 Telegram 官方验证码或扫码确认。"
            "关闭主界面后连接仍在后台运行（可在设置中改为退出时结束）。")
        tip.setWordWrap(True)
        tip.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        root.addWidget(tip)

        self.btn_add.clicked.connect(self.add_account)
        self.btn_login.clicked.connect(self.login_account)
        self.btn_qr.clicked.connect(self.qr_login)
        self.btn_reconnect.clicked.connect(self.reconnect_account)
        self.btn_refresh.clicked.connect(self.refresh_status)
        self.btn_group.clicked.connect(self.set_group)
        self.btn_logout.clicked.connect(self.logout_account)
        self.btn_delete.clicked.connect(self.delete_account)
        self.btn_start_sel.clicked.connect(self.start_selected)
        self.btn_stop_sel.clicked.connect(self.stop_selected)
        self.btn_start_all.clicked.connect(self.start_all)
        self.btn_stop_all.clicked.connect(self.stop_all)
        self.btn_clear_count.clicked.connect(self.clear_sent_count)
        self.search.textChanged.connect(self.refresh)
        self.group_filter.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def _make_table(self):
        from PySide6.QtWidgets import QHeaderView, QTableWidget
        table = QTableWidget(0, 12)
        table.setHorizontalHeaderLabels([
            "选择", "备注", "手机号", "用户名", "分组", "运行状态", "客户端",
            "登录状态", "未读", "最近连接", "最近断开", "异常原因"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(34)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        for col, width in ((0, 42), (1, 110), (2, 128), (3, 110), (4, 76),
                           (5, 88), (6, 78), (7, 76), (8, 48),
                           (9, 122), (10, 122)):
            table.setColumnWidth(col, width)
        return table

    # ---------------- 数据 ----------------
    def refresh(self):
        db = self.backend.db
        accounts = db.list_accounts()
        keyword = self.search.text().strip().lower()
        group = self.group_filter.currentData()
        groups = db.account_groups()
        self.group_filter.blockSignals(True)
        current = self.group_filter.currentData()
        self.group_filter.clear()
        self.group_filter.addItem("全部分组", None)
        for g in groups:
            self.group_filter.addItem(g, g)
        idx = self.group_filter.findData(current)
        self.group_filter.setCurrentIndex(max(0, idx))
        self.group_filter.blockSignals(False)

        rows = []
        for a in accounts:
            if group and a["group_name"] != group:
                continue
            hay = " ".join(str(a.get(k, "")) for k in
                           ("label", "phone", "username", "first_name", "group_name")).lower()
            if keyword and keyword not in hay:
                continue
            rows.append(a)
        self.accounts = rows
        self.account_ids = [a["id"] for a in rows]
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for r, a in enumerate(rows):
            check = QTableWidgetItem("")
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            check.setCheckState(Qt.Unchecked)
            self.table.setItem(r, 0, check)
            values = [
                a["label"], mask_phone(a["phone"]), a["username"],
                a["group_name"],
                STATUS_TEXT.get(a["status"], a["status"]),
                CONNECT_STATE_TEXT.get(a["client_state"] or "", "未连接"),
                AUTH_STATE_TEXT.get(a["auth_state"], a["auth_state"]),
                str(db.unread_total(a["id"])),
                a["last_connect_at"] or "", a["last_disconnect_at"] or "",
                (a["last_error"] or "")[:80],
            ]
            for c, text in enumerate(values, start=1):
                self.table.setItem(r, c, QTableWidgetItem(str(text)))
        self.table.blockSignals(False)
        self.count_label.setText(f"账号 {len(rows)} 个（共 {len(accounts)}）")

    def selected_accounts(self) -> list[dict]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.accounts[r] for r in rows if 0 <= r < len(self.accounts)]

    def checked_accounts(self) -> list[dict]:
        out = []
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item is not None and item.checkState() == Qt.Checked:
                out.append(self.accounts[r])
        return out

    def _targets(self) -> list[dict]:
        return self.checked_accounts() or self.selected_accounts()

    def _current_account(self) -> dict | None:
        r = selected_row(self.table)
        if r < 0 or r >= len(self.accounts):
            QMessageBox.information(self, "提示", "请先在列表中选择一个账号。")
            return None
        return self.accounts[r]

    def _after(self, result=None, error=None):
        if error is not None:
            from ..core.tg_manager import friendly_error
            msg = friendly_error(error)
            self.backend.log("error", "账号", msg)
            QMessageBox.warning(self, "操作失败", msg)
        self.refresh()

    # ---------------- 添加 / 登录 ----------------
    def add_account(self):
        dlg = AddAccountDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        aid = self.backend.db.add_account(dlg.phone.text(), dlg.label.text().strip())
        self.backend.db.update_account(
            aid, session_file=str(session_path(aid)) + ".session",
            auth_state="", status="stopped", group_name=dlg.group.text().strip())
        self.backend.log("info", "账号", f"已添加账号 {dlg.phone.text()}（ID {aid}）")
        self.refresh()

    def login_account(self):
        acc = self._current_account()
        if acc is None:
            return
        if not self.backend.settings.get("api_id") or not self.backend.settings.get("api_hash"):
            QMessageBox.warning(self, "提示", "请先在“设置”页填写 api_id 与 api_hash。")
            return
        aid = acc["id"]
        mgr = self.backend.mgr

        def do_send():
            return mgr.run(mgr.get_handle(aid).login_send_code(acc["phone"]), 120)

        def sent(result, error):
            if error is not None:
                self._after(None, error)
                return
            if result == "already":
                mark_logged_in(self.backend, aid)
                self.refresh()
                return
            self.backend.db.update_account(aid, auth_state="awaiting_code")
            self.refresh()
            code, ok = QInputDialog.getText(
                self, "输入验证码",
                f"Telegram 已向 {acc['phone']} 发送验证码（可能在 Telegram 客户端内收到）。\n请输入验证码：")
            if not ok or not code.strip():
                return
            code = code.strip()

            def do_code():
                return mgr.run(mgr.get_handle(aid).login_submit_code(acc["phone"], code), 120)

            def coded(res2, err2):
                if err2 is not None:
                    self._after(None, err2)
                    return
                if res2 == "password":
                    self.backend.db.update_account(aid, auth_state="awaiting_password")
                    self.refresh()
                    pwd, ok2 = QInputDialog.getText(
                        self, "两步验证", "该账号开启了两步验证，请输入密码：",
                        QLineEdit.Password)
                    if not ok2 or not pwd:
                        return

                    def do_pwd():
                        return mgr.run(mgr.get_handle(aid).login_submit_password(pwd), 120)

                    def pwed(res3, err3):
                        if err3 is not None:
                            self._after(None, err3)
                            return
                        mark_logged_in(self.backend, aid)
                        self.refresh()
                    run_busy(self, self.backend, do_pwd, pwed)
                else:
                    mark_logged_in(self.backend, aid)
                    self.refresh()
            run_busy(self, self.backend, do_code, coded)

        run_busy(self, self.backend, do_send, sent)

    def qr_login(self):
        acc = self._current_account()
        if acc is None:
            return
        if not self.backend.settings.get("api_id") or not self.backend.settings.get("api_hash"):
            QMessageBox.warning(self, "提示", "请先在“设置”页填写 api_id 与 api_hash。")
            return
        self.backend.db.update_account(acc["id"], auth_state="awaiting_qr")
        dlg = QrLoginDialog(self, self.backend, acc)
        dlg.exec()
        self.refresh()

    # ---------------- 连接管理 ----------------
    def start_accounts(self, accounts: list[dict]):
        if not accounts:
            QMessageBox.information(self, "提示", "请先勾选或选择账号。")
            return
        if not self.backend.settings.get("api_id"):
            QMessageBox.warning(self, "提示", "请先在“设置”页填写 API 凭据。")
            return
        ids = [a["id"] for a in accounts]

        def done(result, error):
            if error is not None:
                self.backend.log("error", "账号", f"批量连接失败：{error}")
            ok = sum(1 for v in (result or {}).values() if v)
            self.backend.log("info", "账号", f"批量连接完成：{ok}/{len(ids)} 成功")
            self.refresh()

        self.backend.connect_many(ids, done)

    def stop_accounts(self, accounts: list[dict]):
        if not accounts:
            QMessageBox.information(self, "提示", "请先勾选或选择账号。")
            return
        for a in accounts:
            try:
                self.backend.stop_account(a["id"])
            except Exception as e:  # noqa: BLE001
                self.backend.log("error", "账号", f"停止账号 {a['id']} 失败：{e}")
        self.backend.log("info", "账号", f"已停止 {len(accounts)} 个账号的连接")
        self.refresh()

    def start_selected(self):
        self.start_accounts(self._targets())

    def stop_selected(self):
        self.stop_accounts(self._targets())

    def start_all(self):
        self.start_accounts([a for a in self.accounts if a["auth_state"] == "logged_in"])

    def stop_all(self):
        self.stop_accounts([a for a in self.accounts if a["status"] != "stopped"])

    def reconnect_account(self):
        acc = self._current_account()
        if acc is None:
            return
        aid = acc["id"]
        self.backend.db.update_account(aid, status="connecting", client_state="connecting")
        self.refresh()

        def work():
            return self.backend.connect_account(aid)

        def done(result, error):
            if error is not None:
                self._after(None, error)
                return
            if not result:
                self.backend.db.update_account(aid, status="auth_required",
                                               client_state="disconnected")
                QMessageBox.information(self, "提示", "该账号尚未登录或凭据失效，请点击“登录”。")
            self.refresh()
        run_busy(self, self.backend, work, done)

    def refresh_status(self):
        accounts = self.backend.db.list_accounts()
        if not accounts:
            return
        mgr = self.backend.mgr

        def work():
            results = {}
            for a in accounts:
                try:
                    results[a["id"]] = mgr.run(mgr.get_handle(a["id"]).refresh_auth(), 60)
                except Exception:  # noqa: BLE001
                    results[a["id"]] = None
            return results

        def done(result, error):
            if error is None and result:
                for aid, ok in result.items():
                    if ok is True:
                        self.backend.db.mark_connected(aid)
                        self.backend.db.update_account(aid, auth_state="logged_in")
                    elif ok is False:
                        self.backend.db.update_account(
                            aid, status="auth_required", client_state="disconnected",
                            auth_state="")
                    else:
                        self.backend.db.update_account(aid, status="error")
            self._after(result, error)

        run_busy(self, self.backend, work, done)

    def set_group(self):
        targets = self._targets()
        if not targets:
            QMessageBox.information(self, "提示", "请先勾选或选择账号。")
            return
        current = targets[0]["group_name"] if len(targets) == 1 else ""
        name, ok = QInputDialog.getText(
            self, "设置分组", "分组名称（留空表示移出分组）：", text=current)
        if not ok:
            return
        for a in targets:
            self.backend.db.set_account_group(a["id"], name.strip())
        self.backend.log("info", "账号",
                         f"{len(targets)} 个账号已设置分组「{name.strip() or '无'}」")
        self.refresh()

    def logout_account(self):
        acc = self._current_account()
        if acc is None:
            return
        ret = QMessageBox.question(
            self, "退出登录",
            f"确定让账号「{account_label(acc)}」退出登录吗？\n服务端凭据将失效，需重新验证码登录。")
        if ret != QMessageBox.Yes:
            return
        aid = acc["id"]
        mgr = self.backend.mgr

        def work():
            h = mgr.get_handle(aid)
            mgr.run(h.logout(), 60)

        def done(result, error):
            self.backend.db.update_account(
                aid, status="stopped", client_state="disconnected", auth_state="",
                tg_user_id=None, username="", first_name="")
            self.backend.db.add_conn_event(aid, "stopped", "已退出登录")
            self.backend.log("info", "账号", f"账号 {aid} 已退出登录")
            self._after(result, error)
        run_busy(self, self.backend, work, done)

    def delete_account(self):
        targets = self._targets()
        if not targets:
            QMessageBox.information(self, "提示", "请先选择要删除的账号。")
            return
        names = "、".join(account_label(a) for a in targets[:5])
        ret = QMessageBox.question(
            self, "删除账号",
            f"确定删除 {len(targets)} 个账号（{names}）吗？\n"
            "将同时删除其本地 Session、群组缓存、消息缓存与任务参与记录（发送历史保留）。")
        if ret != QMessageBox.Yes:
            return
        for acc in targets:
            aid = acc["id"]
            self.backend.mgr.drop_handle(aid)
            self.backend.db.delete_account(aid)
            base = str(session_path(aid))
            for suffix in (".session", ".session-journal"):
                p = base + suffix
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            self.backend.log("info", "账号", f"账号 {aid} 已删除")
        self.refresh()

    def clear_sent_count(self):
        targets = self._targets()
        if not targets:
            QMessageBox.information(self, "提示", "请先选择账号。")
            return
        ret = QMessageBox.question(
            self, "清零已发送次数",
            f"确定将 {len(targets)} 个账号的已发送次数清零吗？\n"
            "仅清零计数显示，发送历史保留；已被使用的素材不会因此重新可用。")
        if ret != QMessageBox.Yes:
            return
        for acc in targets:
            self.backend.db.clear_sent_count(acc["id"])
        self.backend.log("info", "账号", f"{len(targets)} 个账号已发送次数已清零")
        self.refresh()

    def on_event(self, event_type: str, payload: dict):
        if event_type in ("account_status", "send_record", "new_message"):
            self.refresh()
