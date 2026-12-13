"""群组管理：同步各账号已加入的群组、批量邀请入群、入群状态检测。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)
from PySide6.QtCore import Qt

from . import theme
from .widgets import account_label, fill_table, make_table, run_busy, selected_row


class JoinDialog(QDialog):
    """输入邀请链接并勾选要加入的账号。"""

    def __init__(self, parent, accounts: list[dict]):
        super().__init__(parent)
        self.setWindowTitle("批量加入群组")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("邀请链接（https://t.me/+xxx 或 https://t.me/joinchat/xxx）或公开频道 @用户名："))
        self.link = QLineEdit()
        lay.addWidget(self.link)
        lay.addWidget(QLabel("选择要加入的账号（可多选）："))
        self.list = QListWidget()
        for a in accounts:
            item = QListWidgetItem(f"{account_label(a)}（{a['phone']}）")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if a["status"] == "online" else Qt.Unchecked)
            item.setData(Qt.UserRole, a["id"])
            self.list.addItem(item)
        lay.addWidget(self.list)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._check)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _check(self):
        if not self.link.text().strip():
            QMessageBox.warning(self, "提示", "请输入邀请链接。")
            return
        if not self.checked_ids():
            QMessageBox.warning(self, "提示", "请至少勾选一个账号。")
            return
        self.accept()

    def checked_ids(self) -> list[int]:
        ids = []
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.checkState() == Qt.Checked:
                ids.append(item.data(Qt.UserRole))
        return ids


class GroupsPage(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        self.group_row_ids: list[int] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("群组管理")
        title.setStyleSheet(theme.PAGE_TITLE_QSS)
        subtitle = QLabel("同步账号已加入的群组，为发送任务挑选目标")
        subtitle.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        root.addLayout(titles)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("账号筛选："))
        self.account_combo = QComboBox()
        self.account_combo.setFixedWidth(200)
        bar.addWidget(self.account_combo)
        self.btn_sync = QPushButton("同步群组列表")
        theme.set_variant(self.btn_sync, "primary")
        self.btn_join = QPushButton("批量加入群组")
        self.btn_check = QPushButton("检查入群状态")
        self.btn_delete = QPushButton("删除缓存记录")
        theme.set_variant(self.btn_delete, "danger")
        for b in (self.btn_sync, self.btn_join, self.btn_check, self.btn_delete):
            bar.addWidget(b)
        bar.addStretch(1)
        root.addLayout(bar)

        self.table = make_table(
            ["账号", "群组ID", "群组名称", "类型", "用户名", "是否在群", "更新时间"])
        root.addWidget(self.table, 1)

        tip = QLabel(
            "“同步群组列表”读取账号真实已加入的群组；“批量加入群组”让多个账号通过同一邀请链接入群。"
            "创建任务时从这里选择目标群组。")
        tip.setWordWrap(True)
        tip.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        root.addWidget(tip)

        self.btn_sync.clicked.connect(self.sync_groups)
        self.btn_join.clicked.connect(self.join_groups)
        self.btn_check.clicked.connect(self.check_membership)
        self.btn_delete.clicked.connect(self.delete_group)
        self.account_combo.currentIndexChanged.connect(self.refresh)
        self.reload_accounts()
        self.refresh()

    def reload_accounts(self):
        self.account_combo.blockSignals(True)
        self.account_combo.clear()
        self.account_combo.addItem("全部账号", None)
        for a in self.backend.db.list_accounts():
            self.account_combo.addItem(f"{account_label(a)}（{a['phone']}）", a["id"])
        self.account_combo.blockSignals(False)

    def refresh(self):
        aid = self.account_combo.currentData()
        groups = self.backend.db.list_groups(aid)
        self.group_row_ids = [g["id"] for g in groups]
        acc_map = {a["id"]: a for a in self.backend.db.list_accounts()}
        rows = []
        for g in groups:
            acc = acc_map.get(g["account_id"])
            rows.append([
                account_label(acc), g["group_id"], g["title"],
                "频道" if g["gtype"] == "channel" else "群组",
                g["username"], "是" if g["is_member"] else "否", g["updated_at"],
            ])
        fill_table(self.table, rows)

    def _selected_ids(self) -> list[int]:
        aid = self.account_combo.currentData()
        if aid is not None:
            return [aid]
        return [a["id"] for a in self.backend.db.list_accounts()]

    def sync_groups(self):
        ids = self._selected_ids()
        if not ids:
            QMessageBox.information(self, "提示", "请先添加并登录账号。")
            return
        mgr = self.backend.mgr
        db = self.backend.db

        def work():
            summary = []
            for aid in ids:
                try:
                    dialogs = mgr.run(mgr.get_handle(aid).list_dialogs(), 300)
                    for d in dialogs:
                        db.upsert_group(aid, d["group_id"], d["title"],
                                        d["gtype"], d["username"], d["is_member"])
                    summary.append(f"账号{aid}：同步到 {len(dialogs)} 个群组/频道")
                except Exception as e:  # noqa: BLE001
                    from ..core.tg_manager import friendly_error
                    summary.append(f"账号{aid}：失败（{friendly_error(e)}）")
            return summary

        def done(result, error):
            if error is not None:
                from ..core.tg_manager import friendly_error
                QMessageBox.warning(self, "同步失败", friendly_error(error))
            elif result:
                self.backend.log("info", "群组", "；".join(result))
                QMessageBox.information(self, "同步完成", "\n".join(result))
            self.refresh()
        run_busy(self, self.backend, work, done)

    def join_groups(self):
        accounts = self.backend.db.list_accounts()
        if not accounts:
            QMessageBox.information(self, "提示", "请先添加并登录账号。")
            return
        dlg = JoinDialog(self, accounts)
        if dlg.exec() != QDialog.Accepted:
            return
        link = dlg.link.text().strip()
        ids = dlg.checked_ids()
        mgr = self.backend.mgr
        db = self.backend.db

        def work():
            summary = []
            for aid in ids:
                try:
                    info = mgr.run(mgr.get_handle(aid).join_group(link), 120)
                    db.upsert_group(aid, info["group_id"], info["title"],
                                    "group", "", 1)
                    state = "原本已在群中" if info["already"] else "成功加入"
                    summary.append(f"账号{aid}：{state}「{info['title']}」")
                except Exception as e:  # noqa: BLE001
                    from ..core.tg_manager import friendly_error
                    summary.append(f"账号{aid}：失败（{friendly_error(e)}）")
            return summary

        def done(result, error):
            if error is not None:
                from ..core.tg_manager import friendly_error
                QMessageBox.warning(self, "操作失败", friendly_error(error))
            elif result:
                self.backend.log("info", "群组", "批量入群：" + "；".join(result))
                QMessageBox.information(self, "批量入群结果", "\n".join(result))
            self.refresh()
        run_busy(self, self.backend, work, done)

    def check_membership(self):
        aid_filter = self.account_combo.currentData()
        groups = self.backend.db.list_groups(aid_filter)
        if not groups:
            QMessageBox.information(self, "提示", "暂无群组缓存，请先同步群组列表。")
            return
        mgr = self.backend.mgr
        db = self.backend.db

        def work():
            changed = 0
            for g in groups:
                try:
                    ok = mgr.run(mgr.get_handle(g["account_id"])
                                 .check_membership(g["group_id"]), 60)
                except Exception:  # noqa: BLE001
                    ok = False
                if int(ok) != g["is_member"]:
                    changed += 1
                db.set_group_member(g["id"], 1 if ok else 0)
            return changed

        def done(result, error):
            if error is None:
                QMessageBox.information(self, "检查完成",
                                        f"已检查 {len(groups)} 条记录，{result} 条状态有变化。")
            self.refresh()
        run_busy(self, self.backend, work, done)

    def delete_group(self):
        r = selected_row(self.table)
        if r < 0 or r >= len(self.group_row_ids):
            QMessageBox.information(self, "提示", "请先选择一条群组记录。")
            return
        ret = QMessageBox.question(self, "删除缓存", "仅删除本地缓存记录，不会让账号退群。确定删除？")
        if ret != QMessageBox.Yes:
            return
        self.backend.db.delete_group(self.group_row_ids[r])
        self.refresh()

    def on_event(self, event_type: str, payload: dict):
        if event_type == "account_status":
            self.reload_accounts()
            self.refresh()