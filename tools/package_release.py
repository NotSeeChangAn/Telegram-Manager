"""把 dist 目录打成可直接分发的 EXE 压缩包，并生成源码包。

用法：
    python tools/package_release.py --version 1.0.0
产物：
    release/TelegramManager_EXE_v1.0.0.zip      完整运行包（EXE + 文档 + 源码副本）
    release/TelegramManager_Source_v1.0.0.zip   纯源码包

EXE 包目录结构：
    Telegram_Manager/
      Telegram_Manager.exe
      _internal/            打包依赖（PyInstaller onedir）
      updater/              更新说明与日志位置（更新逻辑内置在程序里）
      config/               默认配置模板（用户配置在 data/config.json）
      README.txt CHANGELOG.md LICENSE
      source/               源码副本，便于审计
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ("README.md", "CHANGELOG.md", "LICENSE")
SOURCE_DIRS = ("app", "tools", "tests")
SOURCE_FILES = ("main.py", "requirements.txt", "install.bat", "run.bat",
                "build_exe.bat", "TelegramManager.spec")


def _copy_source(dest: Path) -> None:
    for name in SOURCE_FILES:
        src = ROOT / name
        if src.exists():
            shutil.copy2(src, dest / name)
    for name in SOURCE_DIRS:
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(src, dest / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True, help="如 1.0.0")
    args = ap.parse_args(argv)
    tag = args.version if args.version.startswith("v") else f"v{args.version}"
    dist = ROOT / "dist" / "Telegram_Manager"
    exe = dist / "Telegram_Manager.exe"
    if not exe.exists():
        raise SystemExit(f"找不到 {exe}，请先运行 build_exe.bat")

    out_dir = ROOT / "release"
    out_dir.mkdir(exist_ok=True)
    exe_zip = out_dir / f"TelegramManager_EXE_{tag}.zip"
    src_zip = out_dir / f"TelegramManager_Source_{tag}.zip"

    with tempfile.TemporaryDirectory(prefix="tgm_pkg_") as tmp:
        pkg = Path(tmp) / "Telegram_Manager"
        # 1) 复制程序目录，剔除运行数据（data 属于用户本机数据，绝不进更新包）
        shutil.copytree(dist, pkg, ignore=shutil.ignore_patterns("data", "*.log"))
        for stale in ("data", "data_dir.txt"):
            p = pkg / stale
            if p.exists():
                shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink()

        # 2) 文档与目录约定
        (pkg / "updater").mkdir(exist_ok=True)
        (pkg / "updater" / "README.txt").write_text(
            "程序内置远程更新：启动时自动检查 GitHub Releases，也可在\"设置\"里手动检查。\n"
            "更新时先备份旧程序文件，覆盖时跳过 data/（账号、Session、数据库不会被动），\n"
            "新版本启动失败会在 8 秒内自动回滚。更新日志：%TEMP%\\tgm_update_*.log\n",
            encoding="utf-8")
        (pkg / "config").mkdir(exist_ok=True)
        (pkg / "config" / "README.txt").write_text(
            "此处放默认配置模板；实际配置保存在 data/config.json（首次运行自动创建），\n"
            "其中 api_hash 使用当前 Windows 账户的 DPAPI 加密。\n",
            encoding="utf-8")
        for doc in DOCS:
            shutil.copy2(ROOT / doc, pkg / (doc if doc.endswith(".md") else doc))
        shutil.copy2(ROOT / "README.md", pkg / "README.txt")

        # 3) 源码副本
        src_copy = pkg / "source"
        src_copy.mkdir()
        _copy_source(src_copy)

        with zipfile.ZipFile(exe_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for f in sorted(pkg.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(pkg.parent).as_posix())
        print(f"EXE 包：{exe_zip}  {exe_zip.stat().st_size / 1024 / 1024:.1f} MB")

    # 4) 纯源码包（优先用 git archive，保证只含纳入版本管理的文件）
    try:
        subprocess.run(
            ["git", "archive", "--format=zip", f"--prefix=TelegramManager_Source_{tag}/",
             "-o", str(src_zip), "HEAD"],
            cwd=ROOT, check=True)
    except (OSError, subprocess.CalledProcessError):
        with tempfile.TemporaryDirectory(prefix="tgm_src_") as tmp:
            base = Path(tmp) / f"TelegramManager_Source_{tag}"
            base.mkdir()
            _copy_source(base)
            for doc in DOCS:
                shutil.copy2(ROOT / doc, base / doc)
            with zipfile.ZipFile(src_zip, "w", zipfile.ZIP_DEFLATED) as z:
                for f in sorted(base.rglob("*")):
                    if f.is_file():
                        z.write(f, f.relative_to(base.parent).as_posix())
    print(f"源码包：{src_zip}  {src_zip.stat().st_size / 1024:.0f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
