"""回归测试：后台工作线程完成后，回调必须被投递回 GUI 线程。

修复的缺陷：旧实现用 QMetaObject.invokeMethod + Q_ARG(object, ...) 在
PySide6 6.12 上抛 RuntimeError，导致“正在处理”忙碌框永不关闭。
运行：.venv/Scripts/python.exe tests/test_backend_callback.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    import app.paths as paths
    tmp = tempfile.mkdtemp(prefix="tghub_cb_")
    paths.data_dir = lambda: Path(tmp)
    paths.sessions_dir = lambda: Path(tmp) / "sessions"
    paths.db_path = lambda: Path(tmp) / "app.db"

    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv)

    from app.core.backend import Backend
    backend = Backend()

    results = []

    def on_done(result, error):
        results.append((result, error))

    # 模拟账号登录的后台调用：工作线程执行 → 回调必须回到 GUI 线程
    backend.run_bg(lambda: "ok-result", on_done)
    end = time.time() + 5
    while not results and time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    assert results, "回调未在 5 秒内送达 GUI 线程（卡死缺陷复发）"
    assert results[0] == ("ok-result", None), results

    # 异常路径：错误也必须送达
    def boom():
        raise ConnectionError("模拟网络失败")
    backend.run_bg(boom, on_done)
    end = time.time() + 5
    while len(results) < 2 and time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    assert len(results) == 2, "错误回调未送达"
    assert isinstance(results[1][1], ConnectionError)

    backend.shutdown()
    print("后台回调回归测试通过：成功与失败结果均送达 GUI 线程")
    return 0


if __name__ == "__main__":
    sys.exit(main())