"""GUI 离屏冒烟测试：验证全部页面可构建、数据可渲染、无异常。

运行：.venv/Scripts/python.exe tests/test_gui_smoke.py
使用 QT_QPA_PLATFORM=offscreen，无需显示器。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    # 把数据目录指到临时目录，避免污染真实数据
    import app.paths as paths
    tmp = tempfile.mkdtemp(prefix="tghub_smoke_")
    paths.data_dir = lambda: Path(tmp)
    paths.sessions_dir = lambda: Path(tmp) / "sessions"
    paths.db_path = lambda: Path(tmp) / "app.db"

    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv)

    from app.core.backend import Backend
    from app.ui.main_window import MainWindow

    backend = Backend()
    # 造一些本地展示数据（仅界面渲染测试，不涉及 Telegram）
    aid = backend.db.add_account("+8613800000000", "演示账号")
    backend.db.update_account(aid, status="online", auth_state="logged_in")
    gid = backend.db.upsert_group(aid, -1001234, "演示群组", "group")
    backend.db.add_material("演示素材一")
    tid = backend.db.create_task("演示任务", gid)
    backend.db.add_task_item(tid, aid, 0)
    backend.db.add_log("info", "测试", "冒烟测试日志")

    win = MainWindow(backend)
    win.show()
    assert win.stack.count() == 7, "页面数量应为 7"
    for i in range(7):
        win.nav.setCurrentRow(i)
        app.processEvents()
    # 事件分发
    backend._emit("log", {"level": "info", "source": "测试", "message": "事件"})
    backend._emit("task_progress", {"task_id": tid, "done": 0, "total": 1,
                                    "status": "running"})
    app.processEvents()
    # 任务编辑对话框可构建
    from app.ui.tasks_page import TaskEditDialog, RecordsDialog
    dlg = TaskEditDialog(win, backend, backend.db.get_task(tid))
    assert dlg.acc_table.rowCount() == 1
    dlg.deleteLater()
    rec = RecordsDialog(win, backend, tid)
    rec.deleteLater()
    win.close()
    app.processEvents()
    print("GUI 冒烟测试通过：7 个页面构建与事件分发正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())