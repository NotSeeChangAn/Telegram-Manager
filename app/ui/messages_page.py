"""消息管理：素材库的增删改与批量导入；账号自定义内容在任务编辑中设置。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QInputDialog, QLabel, QListWidget,
    QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from app.core import material_gen
from . import theme


class MessagesPage(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        self.material_ids: list[int] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("消息管理（素材库）")
        title.setStyleSheet(theme.PAGE_TITLE_QSS)
        subtitle = QLabel("维护发送素材，支持电影名 / 抖音人物名自动生成，2–8 字")
        subtitle.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        root.addLayout(titles)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_add = QPushButton("添加素材")
        theme.set_variant(self.btn_add, "primary")
        self.btn_generate = QPushButton("自动生成")
        self.btn_generate.setToolTip("按所选类型生成 2–8 字素材（电影名 / 抖音人物名），自动跳过已有内容")
        self.combo_category = QComboBox()
        for key, label in material_gen.CATEGORY_LABELS.items():
            self.combo_category.addItem(label, key)
        self.combo_category.setFixedWidth(104)
        self.spin_generate = QSpinBox()
        self.spin_generate.setRange(1, 50)
        self.spin_generate.setValue(1)
        self.spin_generate.setSuffix(" 条")
        self.spin_generate.setFixedWidth(76)
        for w in (self.btn_add, self.btn_generate, self.combo_category, self.spin_generate):
            bar.addWidget(w)
        bar.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        bar.addWidget(self.count_label)
        root.addLayout(bar)

        bar2 = QHBoxLayout()
        bar2.setSpacing(8)
        self.btn_edit = QPushButton("编辑素材")
        self.btn_delete = QPushButton("删除素材")
        theme.set_variant(self.btn_delete, "danger")
        self.btn_import = QPushButton("批量导入（每行一条）")
        self.btn_select_all = QPushButton("全选")
        self.btn_select_none = QPushButton("取消全选")
        for b in (self.btn_edit, self.btn_delete, self.btn_import,
                  self.btn_select_all, self.btn_select_none):
            bar2.addWidget(b)
        bar2.addStretch(1)
        root.addLayout(bar2)

        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        root.addWidget(self.list, 1)

        tip = QLabel(
            "支持多选：按住 Ctrl 逐条点选、Shift 连选，或点“全选”；选中多条后点“删除素材”可批量删除。"
            "每个素材全局只发一次：某个账号发过之后，其他账号不会再发它，列表里会标出“已用”。"
            "随机模式的任务会从素材库中为每个账号随机分配互不相同的内容，并自动避开该账号近期已发送过的内容。"
            "如需为每个账号固定不同的发言，请在“任务管理 → 编辑任务”中选择“自定义内容”模式。")
        tip.setWordWrap(True)
        tip.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        root.addWidget(tip)

        self.btn_add.clicked.connect(self.add_material)
        self.btn_generate.clicked.connect(self.generate_materials)
        self.btn_edit.clicked.connect(self.edit_material)
        self.btn_delete.clicked.connect(self.delete_material)
        self.btn_import.clicked.connect(self.import_materials)
        self.btn_select_all.clicked.connect(self.list.selectAll)
        self.btn_select_none.clicked.connect(self.list.clearSelection)
        self.refresh()

    def refresh(self):
        materials = self.backend.db.list_materials()
        self.material_ids = [m["id"] for m in materials]
        self.list.clear()
        for m in materials:
            text = m["content"].replace("\n", " ⏎ ")
            if len(text) > 120:
                text = text[:120] + "…"
            mark = "   ·   已用" if m.get("used_by") else ""
            self.list.addItem(f"#{m['id']}　{text}{mark}")
        self.count_label.setText(f"共 {len(materials)} 条素材")

    def _current_id(self) -> int | None:
        r = self.list.currentRow()
        if r < 0 or r >= len(self.material_ids):
            QMessageBox.information(self, "提示", "请先选择一条素材。")
            return None
        return self.material_ids[r]

    def _selected_ids(self) -> list[int]:
        rows = sorted({i.row() for i in self.list.selectedIndexes()})
        return [self.material_ids[r] for r in rows
                if 0 <= r < len(self.material_ids)]

    def add_material(self):
        text, ok = QInputDialog.getMultiLineText(self, "添加素材", "消息内容：")
        if ok and text.strip():
            self.backend.db.add_material(text.strip())
            self.refresh()

    def generate_materials(self):
        count = self.spin_generate.value()
        category = self.combo_category.currentData() or material_gen.CATEGORY_MIXED
        existing = {m["content"] for m in self.backend.db.list_materials()}
        texts = material_gen.generate(count, avoid=existing, category=category)
        if not texts:
            QMessageBox.information(
                self, "提示", "该类别的词条已经用完了，请先清理部分素材、换个类型或再试。")
            return
        for text in texts:
            self.backend.db.add_material(text)
        label = material_gen.CATEGORY_LABELS.get(category, "混合")
        self.backend.log("info", "素材",
                         f"自动生成 {len(texts)} 条素材（{label}，"
                         f"{material_gen.MIN_LEN}–{material_gen.MAX_LEN} 字）")
        self.refresh()
        if len(texts) < count:
            QMessageBox.information(
                self, "提示",
                f"只生成了 {len(texts)} 条（要 {count} 条）：该类别不重复的词条不够了。")

    def edit_material(self):
        ids = self._selected_ids()
        if len(ids) > 1:
            QMessageBox.information(self, "提示", "编辑仅支持单条素材，请只选择一条。")
            return
        mid = self._current_id()
        if mid is None:
            return
        old = next((m["content"] for m in self.backend.db.list_materials()
                    if m["id"] == mid), "")
        text, ok = QInputDialog.getMultiLineText(self, "编辑素材", "消息内容：", old)
        if ok and text.strip():
            self.backend.db.update_material(mid, text.strip())
            self.refresh()

    def delete_material(self):
        ids = self._selected_ids()
        if not ids:
            QMessageBox.information(self, "提示", "请先选择要删除的素材（可多选或全选）。")
            return
        n = len(ids)
        msg = "确定删除这条素材？" if n == 1 else f"确定删除选中的 {n} 条素材？删除后不可恢复。"
        ret = QMessageBox.question(self, "删除素材", msg)
        if ret == QMessageBox.Yes:
            for mid in ids:
                self.backend.db.delete_material(mid)
            self.backend.log("info", "素材", f"删除 {n} 条素材")
            self.refresh()

    def import_materials(self):
        text, ok = QInputDialog.getMultiLineText(
            self, "批量导入", "每行一条消息，空行自动忽略：")
        if not ok:
            return
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        # 与现有素材去重
        existing = {m["content"] for m in self.backend.db.list_materials()}
        added = 0
        for ln in lines:
            if ln not in existing:
                self.backend.db.add_material(ln)
                existing.add(ln)
                added += 1
        self.backend.log("info", "素材", f"批量导入 {added} 条素材（跳过 {len(lines) - added} 条重复/空行）")
        self.refresh()

    def on_event(self, event_type: str, payload: dict):
        pass