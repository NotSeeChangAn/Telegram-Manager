"""任务管理：创建/编辑/启动/暂停/恢复/终止任务，查看发送记录。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSpinBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import theme
from .widgets import (
    RECORD_STATUS_TEXT, TASK_STATUS_TEXT, account_label, fill_table,
    make_table, selected_row,
)


class TaskEditDialog(QDialog):
    """创建/编辑任务：目标群组、参与账号与顺序、内容模式、间隔、轮数、去重。"""

    def __init__(self, parent, backend, task: dict | None = None):
        super().__init__(parent)
        self.backend = backend
        self.task = task
        self.setWindowTitle("编辑任务" if task else "新建任务")
        self.setMinimumSize(760, 720)
        root = QVBoxLayout(self)

        form = QFormLayout()
        self.name = QLineEdit(task["name"] if task else "")
        form.addRow("任务名称：", self.name)

        self.group_combo = QComboBox()
        self._groups = backend.db.list_groups()
        acc_map = {a["id"]: a for a in backend.db.list_accounts()}
        for g in self._groups:
            mark = "" if g["is_member"] else "（未在群）"
            self.group_combo.addItem(
                f"{g['title']}{mark} — 归属 {account_label(acc_map.get(g['account_id']))}",
                g["id"])
        if task:
            idx = next((i for i, g in enumerate(self._groups)
                        if g["id"] == task["group_row_id"]), -1)
            if idx >= 0:
                self.group_combo.setCurrentIndex(idx)
        form.addRow("目标群组：", self.group_combo)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("随机素材（每账号随机分配不同内容）", "random")
        self.mode_combo.addItem("自定义内容（每账号固定不同内容）", "custom")
        if task and task["content_mode"] == "custom":
            self.mode_combo.setCurrentIndex(1)
        form.addRow("内容模式：", self.mode_combo)

        interval_row = QHBoxLayout()
        self.interval_min = QDoubleSpinBox()
        self.interval_min.setRange(0, 3600)
        self.interval_min.setValue(task["interval_min"] if task else 5)
        self.interval_min.setSuffix(" 秒")
        self.interval_max = QDoubleSpinBox()
        self.interval_max.setRange(0, 3600)
        self.interval_max.setValue(task["interval_max"] if task else 15)
        self.interval_max.setSuffix(" 秒")
        interval_row.addWidget(QLabel("最小"))
        interval_row.addWidget(self.interval_min)
        interval_row.addWidget(QLabel("最大（大于最小时随机取值）"))
        interval_row.addWidget(self.interval_max)
        form.addRow("发送间隔：", interval_row)

        self.repeat = QSpinBox()
        self.repeat.setRange(1, 1000)
        self.repeat.setValue(task["repeat_count"] if task else 1)
        form.addRow("重复轮数：", self.repeat)

        self.dedup = QCheckBox("发送前检查，避免重复发送相同内容")
        self.dedup.setChecked(bool(task["dedup"]) if task else True)
        form.addRow("内容去重：", self.dedup)
        root.addLayout(form)

        # 发送后在间隔窗口内自动点击机器人按钮（如“下一页”）
        click_box = QGroupBox("发送后自动点击机器人按钮（在两次发送的间隔内执行）")
        click_outer = QVBoxLayout(click_box)
        self.click_enabled = QCheckBox(
            "启用：每次发送成功后，在账号发送间隔窗口内等待机器人回复并随机点击")
        click_outer.addWidget(self.click_enabled)

        self.click_body = QWidget()
        click_form = QFormLayout(self.click_body)
        self.click_keywords = QLineEdit(
            (task.get("click_keywords") if task else "") or "下一页")
        self.click_keywords.setPlaceholderText("多个关键词用逗号分隔，如：下一页,继续")
        click_form.addRow("按钮关键词：", self.click_keywords)

        count_row = QHBoxLayout()
        self.click_min = QSpinBox()
        self.click_min.setRange(0, 100)
        self.click_min.setValue(int(task["click_min"]) if task else 1)
        self.click_max = QSpinBox()
        self.click_max.setRange(0, 100)
        self.click_max.setValue(int(task["click_max"]) if task else 3)
        count_row.addWidget(QLabel("最小"))
        count_row.addWidget(self.click_min)
        count_row.addWidget(QLabel("最大（每次随机取值）"))
        count_row.addWidget(self.click_max)
        count_row.addStretch(1)
        click_form.addRow("点击次数：", count_row)

        wait_row = QHBoxLayout()
        self.click_wait_reply = QDoubleSpinBox()
        self.click_wait_reply.setRange(0, 120)
        self.click_wait_reply.setDecimals(1)
        self.click_wait_reply.setValue(
            float(task["click_wait_reply"]) if task else 8.0)
        self.click_wait_reply.setSuffix(" 秒")
        wait_row.addWidget(QLabel("等待机器人回复最长"))
        wait_row.addWidget(self.click_wait_reply)
        wait_row.addStretch(1)
        click_form.addRow("回复等待：", wait_row)

        gap_row = QHBoxLayout()
        self.click_gap_min = QDoubleSpinBox()
        self.click_gap_min.setRange(0, 60)
        self.click_gap_min.setDecimals(1)
        self.click_gap_min.setValue(
            float(task["click_gap_min"]) if task else 1.0)
        self.click_gap_max = QDoubleSpinBox()
        self.click_gap_max.setRange(0, 60)
        self.click_gap_max.setDecimals(1)
        self.click_gap_max.setValue(
            float(task["click_gap_max"]) if task else 3.0)
        gap_row.addWidget(QLabel("最小"))
        gap_row.addWidget(self.click_gap_min)
        gap_row.addWidget(QLabel("最大（每次点击间隔随机）"))
        gap_row.addWidget(self.click_gap_max)
        gap_row.addStretch(1)
        click_form.addRow("点击间隔：", gap_row)

        click_tip = QLabel(
            "点击只在两次发送之间的间隔窗口内进行：间隔到点即发送下一条，"
            "未完成的点击自动放弃；建议把发送间隔设为 20 秒以上。"
            "仅点击文字包含关键词的回调按钮，不会点击链接类按钮。")
        click_tip.setWordWrap(True)
        click_tip.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        click_outer.addWidget(self.click_body)
        click_outer.addWidget(click_tip)
        root.addWidget(click_box)

        self.click_enabled.setChecked(
            bool(task["auto_click"]) if task else False)
        self.click_enabled.toggled.connect(self.click_body.setEnabled)
        self.click_body.setEnabled(self.click_enabled.isChecked())

        root.addWidget(QLabel("参与账号（勾选参与；双击“自定义内容”列编辑；用上下移动调整发言顺序）："))
        self.acc_table = QTableWidget(0, 6)
        self.acc_table.setHorizontalHeaderLabels(
            ["参与", "ID", "备注/手机号", "状态", "自定义内容", "入群"])
        self.acc_table.verticalHeader().setVisible(False)
        self.acc_table.setEditTriggers(
            QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.acc_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        root.addWidget(self.acc_table, 1)

        order_row = QHBoxLayout()
        self.btn_up = QPushButton("上移")
        self.btn_down = QPushButton("下移")
        order_row.addWidget(self.btn_up)
        order_row.addWidget(self.btn_down)
        order_row.addStretch(1)
        root.addLayout(order_row)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.btn_up.clicked.connect(lambda: self._move(-1))
        self.btn_down.clicked.connect(lambda: self._move(1))
        self._load_accounts()

    def _load_accounts(self):
        accounts = self.backend.db.list_accounts()
        items = {}
        if self.task:
            items = {it["account_id"]: it
                     for it in self.backend.db.list_task_items(self.task["id"])}
        group_row_id = self.group_combo.currentData()
        member_aids = set()
        if group_row_id is not None:
            g = self.backend.db.get_group(group_row_id)
            if g:
                # 同一目标群组下所有已入群的账号
                for gg in self.backend.db.list_groups():
                    if gg["group_id"] == g["group_id"] and gg["is_member"]:
                        member_aids.add(gg["account_id"])
        self.acc_table.setRowCount(len(accounts))
        ordered = sorted(accounts, key=lambda a: items[a["id"]]["seq"]
                         if a["id"] in items else 9999)
        for r, a in enumerate(ordered):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            check.setCheckState(Qt.Checked if a["id"] in items else Qt.Unchecked)
            self.acc_table.setItem(r, 0, check)
            id_item = QTableWidgetItem(str(a["id"]))
            id_item.setFlags(id_item.flags() & ~Qt.ItemIsEditable)
            self.acc_table.setItem(r, 1, id_item)
            name_item = QTableWidgetItem(f"{account_label(a)}（{a['phone']}）")
            name_item.setFlags(name_item.flags() & ~Qt.ItemIsEditable)
            self.acc_table.setItem(r, 2, name_item)
            st = QTableWidgetItem("在线" if a["status"] == "online" else "离线")
            st.setFlags(st.flags() & ~Qt.ItemIsEditable)
            self.acc_table.setItem(r, 3, st)
            custom = items[a["id"]]["custom_content"] if a["id"] in items else ""
            self.acc_table.setItem(r, 4, QTableWidgetItem(custom))
            member = QTableWidgetItem("是" if a["id"] in member_aids else "否/未知")
            member.setFlags(member.flags() & ~Qt.ItemIsEditable)
            self.acc_table.setItem(r, 5, member)

    def _move(self, delta: int):
        r = self.acc_table.currentRow()
        nr = r + delta
        if r < 0 or nr < 0 or nr >= self.acc_table.rowCount():
            return
        for c in range(self.acc_table.columnCount()):
            a = self.acc_table.takeItem(r, c)
            b = self.acc_table.takeItem(nr, c)
            self.acc_table.setItem(r, c, b)
            self.acc_table.setItem(nr, c, a)
        self.acc_table.setCurrentCell(nr, 0)

    def _validate(self):
        if not self.name.text().strip():
            QMessageBox.warning(self, "提示", "请填写任务名称。")
            return
        if self.group_combo.currentData() is None:
            QMessageBox.warning(self, "提示", "请选择目标群组（先在群组管理中同步）。")
            return
        if self.interval_max.value() < self.interval_min.value():
            QMessageBox.warning(self, "提示", "最大间隔不能小于最小间隔。")
            return
        checked = []
        for r in range(self.acc_table.rowCount()):
            if self.acc_table.item(r, 0).checkState() == Qt.Checked:
                aid = int(self.acc_table.item(r, 1).text())
                custom = self.acc_table.item(r, 4).text().strip()
                checked.append((aid, custom))
        if not checked:
            QMessageBox.warning(self, "提示", "请至少勾选一个参与账号。")
            return
        if self.mode_combo.currentData() == "custom":
            missing = [aid for aid, c in checked if not c]
            if missing:
                QMessageBox.warning(self, "提示",
                                    f"自定义模式下账号 {missing} 尚未填写内容。")
                return
            contents = [c for _, c in checked]
            if len(set(contents)) != len(contents):
                ret = QMessageBox.question(
                    self, "内容重复", "多个账号的自定义内容相同，确定继续？")
                if ret != QMessageBox.Yes:
                    return
        if self.click_enabled.isChecked():
            if not self.click_keywords.text().strip():
                QMessageBox.warning(self, "提示", "请填写要点击的按钮关键词。")
                return
            if self.click_max.value() < self.click_min.value():
                QMessageBox.warning(self, "提示", "点击次数最大不能小于最小。")
                return
            if self.click_gap_max.value() < self.click_gap_min.value():
                QMessageBox.warning(self, "提示", "点击间隔最大不能小于最小。")
                return
        self._checked = checked
        self.accept()

    def save(self) -> int:
        db = self.backend.db
        fields = dict(
            name=self.name.text().strip(),
            group_row_id=self.group_combo.currentData(),
            content_mode=self.mode_combo.currentData(),
            interval_min=self.interval_min.value(),
            interval_max=self.interval_max.value(),
            repeat_count=self.repeat.value(),
            dedup=1 if self.dedup.isChecked() else 0,
            auto_click=1 if self.click_enabled.isChecked() else 0,
            click_keywords=self.click_keywords.text().strip(),
            click_min=self.click_min.value(),
            click_max=self.click_max.value(),
            click_wait_reply=self.click_wait_reply.value(),
            click_gap_min=self.click_gap_min.value(),
            click_gap_max=self.click_gap_max.value(),
        )
        if self.task:
            task_id = self.task["id"]
            db.update_task(task_id, **fields)
            db.clear_task_items(task_id)
        else:
            task_id = db.create_task(**fields)
        for seq, (aid, custom) in enumerate(self._checked):
            db.add_task_item(task_id, aid, seq, custom)
        return task_id


class RecordsDialog(QDialog):
    """发送记录查看：可按任务、账号筛选。"""

    def __init__(self, parent, backend, task_id: int | None = None):
        super().__init__(parent)
        self.backend = backend
        self.setWindowTitle("发送记录")
        self.resize(860, 520)
        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("任务："))
        self.task_combo = QComboBox()
        self.task_combo.addItem("全部任务", None)
        for t in backend.db.list_tasks():
            self.task_combo.addItem(f"#{t['id']} {t['name']}", t["id"])
        if task_id is not None:
            idx = next((i for i in range(self.task_combo.count())
                        if self.task_combo.itemData(i) == task_id), 0)
            self.task_combo.setCurrentIndex(idx)
        bar.addWidget(self.task_combo)
        bar.addWidget(QLabel("账号："))
        self.acc_combo = QComboBox()
        self.acc_combo.addItem("全部账号", None)
        for a in backend.db.list_accounts():
            self.acc_combo.addItem(account_label(a), a["id"])
        bar.addWidget(self.acc_combo)
        btn = QPushButton("刷新")
        btn.clicked.connect(self.refresh)
        bar.addWidget(btn)
        bar.addStretch(1)
        root.addLayout(bar)
        self.table = make_table(
            ["时间", "账号", "任务", "状态", "内容", "按钮点击", "失败原因"])
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        root.addWidget(self.table, 1)
        self.task_combo.currentIndexChanged.connect(self.refresh)
        self.acc_combo.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self):
        records = self.backend.db.list_send_records(
            self.task_combo.currentData(), self.acc_combo.currentData(), 1000)
        acc_map = {a["id"]: account_label(a) for a in self.backend.db.list_accounts()}
        task_map = {t["id"]: t["name"] for t in self.backend.db.list_tasks()}
        rows = []
        for r in records:
            content = r["content"].replace("\n", " ")
            if len(content) > 60:
                content = content[:60] + "…"
            rows.append([
                r["created_at"], acc_map.get(r["account_id"], f"账号{r['account_id']}"),
                task_map.get(r["task_id"], "—"),
                RECORD_STATUS_TEXT.get(r["status"], r["status"]),
                content, r.get("click_info", ""), r["error"],
            ])
        fill_table(self.table, rows)


class TasksPage(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        self.task_ids: list[int] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("任务管理")
        title.setStyleSheet(theme.PAGE_TITLE_QSS)
        subtitle = QLabel("创建发送任务、控制运行状态并查看发送记录")
        subtitle.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        root.addLayout(titles)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_new = QPushButton("新建任务")
        theme.set_variant(self.btn_new, "primary")
        self.btn_edit = QPushButton("编辑任务")
        self.btn_start = QPushButton("启动")
        self.btn_pause = QPushButton("暂停")
        self.btn_resume = QPushButton("恢复")
        self.btn_stop = QPushButton("终止")
        self.btn_delete = QPushButton("删除")
        theme.set_variant(self.btn_delete, "danger")
        self.btn_records = QPushButton("发送记录")
        for b in (self.btn_new, self.btn_edit, self.btn_start, self.btn_pause,
                  self.btn_resume, self.btn_stop, self.btn_delete, self.btn_records):
            bar.addWidget(b)
        bar.addStretch(1)
        root.addLayout(bar)

        self.table = make_table(
            ["ID", "名称", "目标群组", "模式", "自动点击", "账号数", "轮数",
             "进度", "状态", "最近错误"])
        root.addWidget(self.table, 1)

        tip = QLabel(
            "任务按勾选顺序依次发送，账号之间按设定间隔（可随机）等待；"
            "每次发送前自动检查入群状态与素材全局去重：任何账号发过的素材，其他账号不再使用。"
            "可在编辑任务中开启“发送后自动点击机器人按钮”，在两次发送的间隔内随机点击“下一页”等按钮。"
            "遇到 FloodWait 会如实记录并跳过，不绕过平台限制。")
        tip.setWordWrap(True)
        tip.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        root.addWidget(tip)

        self.btn_new.clicked.connect(self.new_task)
        self.btn_edit.clicked.connect(self.edit_task)
        self.btn_start.clicked.connect(self.start_task)
        self.btn_pause.clicked.connect(self.pause_task)
        self.btn_resume.clicked.connect(self.resume_task)
        self.btn_stop.clicked.connect(self.stop_task)
        self.btn_delete.clicked.connect(self.delete_task)
        self.btn_records.clicked.connect(self.show_records)
        self.refresh()

    def refresh(self):
        db = self.backend.db
        tasks = db.list_tasks()
        self.task_ids = [t["id"] for t in tasks]
        group_map = {g["id"]: g["title"] for g in db.list_groups()}
        rows = []
        for t in tasks:
            n_items = len(db.list_task_items(t["id"]))
            if t.get("auto_click"):
                kw = (t.get("click_keywords") or "下一页").strip() or "下一页"
                click_text = f"{kw} ×{t['click_min']}-{t['click_max']}"
            else:
                click_text = "—"
            rows.append([
                t["id"], t["name"],
                group_map.get(t["group_row_id"], "（群组已删除）"),
                "随机素材" if t["content_mode"] == "random" else "自定义",
                click_text,
                n_items, t["repeat_count"],
                f"{t['progress_done']}/{t['progress_total']}",
                TASK_STATUS_TEXT.get(t["status"], t["status"]),
                t["last_error"],
            ])
        fill_table(self.table, rows)

    def _current_task(self) -> dict | None:
        r = selected_row(self.table)
        if r < 0 or r >= len(self.task_ids):
            QMessageBox.information(self, "提示", "请先选择一个任务。")
            return None
        return self.backend.db.get_task(self.task_ids[r])

    def new_task(self):
        if not self.backend.db.list_groups():
            QMessageBox.information(self, "提示", "请先在“群组管理”中同步或加入目标群组。")
            return
        dlg = TaskEditDialog(self, self.backend)
        if dlg.exec() == QDialog.Accepted:
            tid = dlg.save()
            self.backend.log("info", "任务", f"已创建任务 #{tid}")
            self.refresh()

    def edit_task(self):
        task = self._current_task()
        if task is None:
            return
        if task["status"] in ("running", "paused"):
            QMessageBox.warning(self, "提示", "运行中/暂停中的任务不能编辑，请先终止。")
            return
        dlg = TaskEditDialog(self, self.backend, task)
        if dlg.exec() == QDialog.Accepted:
            dlg.save()
            self.refresh()

    def start_task(self):
        task = self._current_task()
        if task is None:
            return
        if self.backend.engine.is_running(task["id"]):
            QMessageBox.information(self, "提示", "任务已在运行。")
            return
        if not self.backend.settings.get("api_id"):
            QMessageBox.warning(self, "提示", "请先在“设置”页配置 API 凭据。")
            return
        self.backend.engine.start_task(task["id"])
        self.refresh()

    def pause_task(self):
        task = self._current_task()
        if task and self.backend.engine.pause_task(task["id"]):
            self.refresh()

    def resume_task(self):
        task = self._current_task()
        if task and self.backend.engine.resume_task(task["id"]):
            self.refresh()

    def stop_task(self):
        task = self._current_task()
        if task is None:
            return
        ret = QMessageBox.question(self, "终止任务", f"确定终止任务「{task['name']}」？")
        if ret == QMessageBox.Yes:
            self.backend.engine.stop_task(task["id"])
            self.refresh()

    def delete_task(self):
        task = self._current_task()
        if task is None:
            return
        if self.backend.engine.is_running(task["id"]):
            QMessageBox.warning(self, "提示", "请先终止运行中的任务再删除。")
            return
        ret = QMessageBox.question(self, "删除任务",
                                   f"确定删除任务「{task['name']}」及其发送记录？")
        if ret == QMessageBox.Yes:
            self.backend.db.delete_task(task["id"])
            self.refresh()

    def show_records(self):
        task = self._current_task()
        dlg = RecordsDialog(self, self.backend, task["id"] if task else None)
        dlg.exec()

    def on_event(self, event_type: str, payload: dict):
        if event_type in ("task_progress", "send_record"):
            self.refresh()