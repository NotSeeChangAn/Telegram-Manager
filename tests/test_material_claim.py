"""素材全局一次性占用：一个账号发过，其他账号就不再发同一条。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.paths as paths


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="tghub_claim_"))
    paths.data_dir = lambda: tmp
    paths.sessions_dir = lambda: tmp / "sessions"
    paths.db_path = lambda: tmp / "app.db"

    from app.core.task_engine import TaskEngine
    from app.db import Database

    db = Database()
    a = db.add_account("+8613800000001", "账号A")
    b = db.add_account("+8613800000002", "账号B")
    db.add_material("流浪地球")
    db.add_material("霸王别姬")

    # 1) 数据库层：同一条素材只能被一个账号占到
    assert db.claim_material("流浪地球", a) is True
    assert db.claim_material("流浪地球", b) is False, "第二个账号不应能占用同一素材"
    db.release_material("流浪地球", a)
    assert db.claim_material("流浪地球", b) is True, "释放后应可被其他账号占用"
    db.release_material("流浪地球", b)

    # 2) 引擎层：两个账号依次取内容，必须不同；素材用尽后返回 None
    engine = TaskEngine(db, manager=None, emit=lambda *a, **k: None, settings={})
    task = {"content_mode": "random", "dedup": 1}
    used: set[str] = set()
    first = engine._pick_content(task, {"account_id": a}, -100, used)
    second = engine._pick_content(task, {"account_id": b}, -100, used)
    assert first and second and first != second, f"两个账号拿到同一素材：{first}"
    print("账号A ->", first, "| 账号B ->", second)

    third = engine._pick_content(task, {"account_id": a}, -100, used)
    assert third is None, "素材用尽后不应再返回内容"
    print("素材用尽 -> None")

    # 3) 已占用的素材不会出现在可用列表里，但会标记 used_by
    used_rows = [m for m in db.list_materials() if m["used_by"]]
    assert len(used_rows) == 2, f"应有 2 条标记已用，实际 {used_rows}"
    print("已用标记：", [(m["id"], m["content"], m["used_by"]) for m in used_rows])
    print("素材独占测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
