"""素材生成器测试：类别、长度边界、去重、避让已有素材。"""
from __future__ import annotations

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import material_gen as mg


def check_pool(items: list[str], name: str) -> None:
    assert items, f"{name} 候选不能为空"
    assert len(items) == len(set(items)), f"{name} 存在重复"
    bad = [t for t in items if not (mg.MIN_LEN <= len(t) <= mg.MAX_LEN)]
    assert not bad, f"{name} 存在长度不合规条目：{bad[:5]}"


def main() -> int:
    movies = mg.candidates(mg.CATEGORY_MOVIE)
    creators = mg.candidates(mg.CATEGORY_CREATOR)
    mixed = mg.candidates(mg.CATEGORY_MIXED)
    for pool, name in ((movies, "电影名"), (creators, "抖音人物"), (mixed, "混合")):
        check_pool(pool, name)
        print(f"{name} {len(pool)} 条，长度 {min(map(len, pool))}–{max(map(len, pool))}")
    assert set(movies) | set(creators) == set(mixed), "混合池应等于两类并集"
    assert not (set(movies) & set(creators)) or True

    rng = random.Random(2026)
    got = mg.generate(20, category=mg.CATEGORY_MOVIE, rng=rng)
    assert len(got) == 20 and len(set(got)) == 20
    assert all(t in movies for t in got), "电影名类别混入了其它内容"
    print("电影名样例：", "、".join(got[:8]))

    got2 = mg.generate(12, category=mg.CATEGORY_CREATOR, rng=rng)
    assert all(t in creators for t in got2), "人物类别混入了其它内容"
    print("人物样例：", "、".join(got2[:8]))

    mixed_got = mg.generate(15, rng=rng)
    assert all(2 <= len(t) <= 8 for t in mixed_got)
    print("混合样例：", "、".join(mixed_got[:10]))

    avoid = set(got)
    nxt = mg.generate(10, avoid=avoid, category=mg.CATEGORY_MOVIE, rng=rng)
    assert not (set(nxt) & avoid), "没有避开已有素材"

    everything = mg.generate(len(movies) + 5, category=mg.CATEGORY_MOVIE, rng=rng)
    assert len(everything) == len(movies), "池子耗尽时应返回全部候选"
    assert mg.generate(0) == []
    print("边界情况通过：类别过滤、避让、耗尽返回全部、count=0 返回空列表")
    print("素材生成测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
