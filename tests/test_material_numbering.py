"""素材编号规则：空库从 1 开始，否则接着现有最大编号继续，不留空档。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.paths as paths


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="tghub_num_"))
    paths.data_dir = lambda: tmp
    paths.sessions_dir = lambda: tmp / "sessions"
    paths.db_path = lambda: tmp / "app.db"

    from app.db import Database

    db = Database()

    ids = [db.add_material(f"电影{i}") for i in range(3)]
    assert ids == [1, 2, 3], f"空库应从 1 开始连续编号，实际 {ids}"
    print("空库新增 ->", ids)

    for mid in ids:
        db.delete_material(mid)
    assert db.list_materials() == []
    assert db.add_material("删空后再加") == 1, "删空后应重新从 1 开始"
    print("删空后新增 -> 1")

    assert db.add_material("第二条") == 2
    last = db.list_materials()[-1]
    assert db.add_material("第三条") == last["id"] + 1, "应接着最后一个编号继续"
    print("继续新增 ->", [m["id"] for m in db.list_materials()])

    # 删掉末尾一条后再加，编号回到被删的那个位置，不跳号
    top = db.list_materials()[-1]["id"]
    db.delete_material(top)
    assert db.add_material("补回") == top, f"应复用最后编号 {top}"
    print(f"删除最后一条（#{top}）后新增 -> {top}")

    print("素材编号测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
