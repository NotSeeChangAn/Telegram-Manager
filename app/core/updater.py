"""远程更新核心：GitHub Releases 版本检查、下载、校验、自替换与失败回滚。

设计要点：
- 只用标准库（urllib/json/zipfile/hashlib），不引入新依赖，便于测试与打包；
- 版本清单固定为 GitHub 仓库的 latest release，标签形如 v1.0.0；
- 资产优先选择文件名含 EXE 的 zip，其次任意 zip，排除源码包；
- 下载后按 Release 提供的 SHA256（digest 字段）校验，并做 zip 完整性检查；
- 替换通过一个独立 PowerShell 脚本完成：等待本进程退出 → 先把当前程序文件
  备份到临时目录（排除 data/）→ robocopy 覆盖程序目录（绝不碰 data/）→ 启动
  新版本 → 8 秒内进程退出则自动用备份回滚并重启旧版本 → 清理临时文件。

本模块不导入 PySide6，也不依赖 app 包内其他模块，可单独测试。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_API_BASE = "https://api.github.com"
DEFAULT_WEB_BASE = "https://github.com"
TIMEOUT = 20
CHUNK = 256 * 1024

# 发布包命名约定：TelegramManager_EXE_v1.0.1.zip。备用检测通道靠它拼下载地址。
ASSET_PREFIX = "TelegramManager_EXE_"

# 内置更新仓库：程序启动即按此地址检查，用户无需填写。
# 自行部署时可直接改这里，或用环境变量 TGHUB_UPDATE_REPO 临时覆盖。
BUILTIN_REPO = "NotSeeChangAn/Telegram-Manager"


class UpdateError(Exception):
    """更新过程中的可读错误。"""


@dataclass
class UpdateInfo:
    version: str
    tag: str
    notes: str
    page_url: str
    asset_name: str
    asset_url: str
    asset_size: int
    asset_digest: str = ""  # 形如 "sha256:xxxx"，旧 Release 可能为空
    published_at: str = ""


# ---------------- 版本与仓库 ----------------
def parse_version(text: str) -> tuple[int, ...]:
    """把 'v1.1.0'、'1.2' 等解析成可比较的整数元组。"""
    core = re.split(r"[+\-]", str(text or "").strip().lstrip("vV"))[0]
    nums = re.findall(r"\d+", core)
    return tuple(int(n) for n in nums) or (0,)


def is_newer(remote: str, current: str) -> bool:
    a, b = parse_version(remote), parse_version(current)
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def normalize_repo(text: str) -> str:
    """接受 'owner/repo'、完整 GitHub 地址或 .git 结尾，统一为 owner/repo。"""
    raw = (text or "").strip()
    if not raw:
        return ""
    raw = raw.rstrip("/")
    if raw.endswith(".git"):
        raw = raw[:-4]
    m = re.search(r"github\.com[/:]([^/]+)/([^/]+)", raw)
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    parts = raw.split("/")
    if len(parts) == 2 and all(parts):
        return f"{parts[0]}/{parts[1]}"
    return ""


def _api_base() -> str:
    """允许通过环境变量指向镜像/代理网关（默认官方 api.github.com）。"""
    return (os.environ.get("TGHUB_UPDATE_API") or DEFAULT_API_BASE).rstrip("/")


def _web_base() -> str:
    """发布页地址，仅用于 API 受限时的备用检测（环境变量供测试使用）。"""
    return (os.environ.get("TGHUB_UPDATE_WEB") or DEFAULT_WEB_BASE).rstrip("/")


def builtin_repo() -> str:
    """内置更新仓库；环境变量仅用于自测或分支部署。"""
    return normalize_repo(os.environ.get("TGHUB_UPDATE_REPO") or BUILTIN_REPO)


def _request(url: str, accept: str | None = None) -> urllib.request.Request:
    headers = {"User-Agent": "TelegramHub-Updater", "Accept": accept or "application/json"}
    return urllib.request.Request(url, headers=headers)


# ---------------- HTTPS 证书 ----------------
# 有些精简版 Windows / 老系统根证书不全，或者本地代理改写了证书链，
# 会报 CERTIFICATE_VERIFY_FAILED。优先用随包携带的 certifi 根证书；
# 仍失败时降级为不校验证书（下载后依旧做 SHA256 与 zip 完整性校验），
# 并把原因写进 LAST_SSL_NOTE 供界面展示。
LAST_SSL_NOTE = ""
_VERIFIED_CTX: ssl.SSLContext | None = None
_UNVERIFIED_CTX: ssl.SSLContext | None = None


def _certifi_cafile() -> str:
    try:
        import certifi
        path = certifi.where()
        return path if Path(path).exists() else ""
    except Exception:  # noqa: BLE001
        return ""


def ssl_context(verify: bool = True) -> ssl.SSLContext:
    global _VERIFIED_CTX, _UNVERIFIED_CTX
    if not verify:
        if _UNVERIFIED_CTX is None:
            _UNVERIFIED_CTX = ssl._create_unverified_context()
        return _UNVERIFIED_CTX
    if _VERIFIED_CTX is None:
        cafile = _certifi_cafile()
        try:
            _VERIFIED_CTX = ssl.create_default_context(cafile=cafile or None)
        except Exception:  # noqa: BLE001
            _VERIFIED_CTX = ssl.create_default_context()
    return _VERIFIED_CTX


def is_cert_error(err: BaseException) -> bool:
    if isinstance(err, ssl.SSLCertVerificationError):
        return True
    reason = getattr(err, "reason", None)
    if isinstance(reason, ssl.SSLCertVerificationError):
        return True
    text = str(reason or err).upper()
    return "CERTIFICATE_VERIFY_FAILED" in text


def open_url(req: urllib.request.Request, timeout: float = TIMEOUT):
    """打开请求；证书校验失败时降级一次，其余错误照常抛出。"""
    global LAST_SSL_NOTE
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=ssl_context())
    except urllib.error.URLError as e:
        if not is_cert_error(e):
            raise
        LAST_SSL_NOTE = ("本机未能验证 GitHub 的 HTTPS 证书（可能是系统根证书缺失或被代理改写），"
                         "本次更新已降级为不校验证书，下载后仍会校验安装包。")
        return urllib.request.urlopen(req, timeout=timeout, context=ssl_context(False))


# ---------------- 检查更新 ----------------
def check_update(repo: str, current_version: str, timeout: float = TIMEOUT) -> UpdateInfo | None:
    """查询最新 Release；无更新返回 None，网络/格式问题抛 UpdateError。"""
    global LAST_SSL_NOTE
    LAST_SSL_NOTE = ""
    slug = normalize_repo(repo)
    if not slug:
        raise UpdateError("版本仓库地址无效，应填写 owner/repo 或 GitHub 仓库链接")
    url = f"{_api_base()}/repos/{slug}/releases/latest"
    try:
        with open_url(_request(url), timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError(
                f"仓库 {slug} 不存在，或还没有发布 Release（HTTP 404）") from e
        if e.code in (403, 429):
            # API 匿名额度是按 IP 算的，同一出口网络的用户会互相挤占。
            # 这里改走发布页（不受 API 限额约束）兜底，失败才把限额提示抛给用户。
            try:
                return check_update_web(repo, current_version, timeout=timeout)
            except UpdateError:
                raise UpdateError(rate_limit_hint(e)) from e
        raise UpdateError(f"检查更新失败：HTTP {e.code} {e.reason}") from e
    except urllib.error.URLError as e:
        raise UpdateError(
            f"无法连接 GitHub（{e.reason}）。国内网络可能需要代理或稍后重试") from e
    except (TimeoutError, json.JSONDecodeError) as e:
        raise UpdateError(f"检查更新失败：{e}") from e

    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        raise UpdateError("Release 数据缺少版本号（tag_name）")
    if not is_newer(tag, current_version):
        return None

    assets = data.get("assets") or []
    asset = pick_asset(assets)
    return UpdateInfo(
        version=tag.lstrip("vV"),
        tag=tag,
        notes=str(data.get("body") or "").strip(),
        page_url=str(data.get("html_url") or ""),
        asset_name=asset["name"],
        asset_url=asset["browser_download_url"],
        asset_size=int(asset.get("size") or 0),
        asset_digest=str(asset.get("digest") or ""),
        published_at=str(data.get("published_at") or ""),
    )


def rate_limit_hint(err: urllib.error.HTTPError) -> str:
    """把 403/429 翻译成用户能理解的说明，并带上恢复时间（如有）。"""
    hint = "GitHub 接口访问受限（HTTP {}）：匿名调用额度是按网络出口 IP 共享的，" \
           "同一网络下请求较多时会暂时用尽".format(err.code)
    headers = getattr(err, "headers", None)
    reset = headers.get("X-RateLimit-Reset") if headers is not None else None
    if reset and str(reset).isdigit():
        minutes = int((int(reset) - time.time()) // 60)
        if minutes >= 0:
            hint += f"，约 {minutes} 分钟后恢复"
    return hint + "。也可以点“打开下载页”手动下载安装包。"


def tag_from_url(url: str) -> str:
    """从发布页跳转后的地址里取出标签，如 .../releases/tag/v1.2.1 → v1.2.1。"""
    m = re.search(r"/releases/tag/([^/?#]+)", url or "")
    return urllib.parse.unquote(m.group(1)) if m else ""


def check_update_web(repo: str, current_version: str,
                     timeout: float = TIMEOUT) -> UpdateInfo | None:
    """备用检测：读发布页跳转地址拿版本号，不消耗 API 额度。

    拿不到 Release 资产摘要（digest），因此下载后只做 zip 完整性校验。
    """
    slug = normalize_repo(repo)
    if not slug:
        raise UpdateError("版本仓库地址无效，应填写 owner/repo 或 GitHub 仓库链接")
    page = f"{_web_base()}/{slug}/releases/latest"
    try:
        with open_url(_request(page, accept="text/html"), timeout=timeout) as resp:
            final_url = resp.geturl()
    except urllib.error.URLError as e:
        raise UpdateError(f"无法打开发布页：{getattr(e, 'reason', e)}") from e

    tag = tag_from_url(final_url)
    if not tag:
        raise UpdateError("发布页没有跳转到版本标签，无法判断最新版本")
    if not is_newer(tag, current_version):
        return None

    asset_name = f"{ASSET_PREFIX}{tag}.zip"
    asset_url = (f"{_web_base()}/{slug}/releases/download/{tag}/"
                 f"{urllib.parse.quote(asset_name)}")
    size = 0
    try:
        req = _request(asset_url, accept="application/octet-stream")
        req.method = "HEAD"
        with open_url(req, timeout=timeout) as resp:
            size = int(resp.headers.get("Content-Length") or 0)
    except urllib.error.HTTPError as e:
        raise UpdateError(
            f"发布页显示 {tag}，但下载地址上找不到 {asset_name}（HTTP {e.code}），"
            "请点“打开下载页”手动下载。") from e
    except urllib.error.URLError as e:
        raise UpdateError(f"无法连接下载地址：{getattr(e, 'reason', e)}") from e

    return UpdateInfo(
        version=tag.lstrip("vV"),
        tag=tag,
        notes="（本次通过发布页备用通道检测，未读取更新说明）",
        page_url=f"{_web_base()}/{slug}/releases/tag/{tag}",
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=size,
    )


def pick_asset(assets: list[dict]) -> dict:
    """优先 EXE 程序包 zip，排除源码包；分数相同取体积更大的。"""
    zips = [a for a in assets
            if str(a.get("name", "")).lower().endswith(".zip")
            and a.get("browser_download_url")]
    if not zips:
        raise UpdateError("最新 Release 中没有 .zip 安装包，无法自动更新")

    def score(a: dict) -> int:
        name = str(a.get("name", "")).lower()
        s = 0
        if "exe" in name:
            s += 2
        if "完整" in name or "source" in name or "源码" in name:
            s -= 3
        return s

    return max(zips, key=lambda a: (score(a), int(a.get("size") or 0)))


# ---------------- 下载与校验 ----------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def download_asset(url: str, dest: Path, expected_digest: str = "",
                   on_progress=None, timeout: float = 120) -> Path:
    """流式下载并校验 SHA256；on_progress(done, total) 用于界面进度。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = _request(url, accept="application/octet-stream")
    h = hashlib.sha256()
    done = 0
    try:
        with open_url(req, timeout=timeout) as resp, open(dest, "wb") as f:
            total = int(resp.headers.get("Content-Length") or 0)
            while True:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if on_progress is not None:
                    on_progress(done, total)
    except urllib.error.URLError as e:
        raise UpdateError(f"下载安装包失败：{e.reason}") from e

    expect = expected_digest.split(":", 1)[-1].strip().lower()
    if expect and h.hexdigest() != expect:
        dest.unlink(missing_ok=True)
        raise UpdateError("安装包校验失败：SHA256 与 Release 记录不一致，已删除下载文件")
    return dest


# ---------------- 解包与定位 ----------------
def extract_package(zip_path: Path, staging: Path) -> None:
    """安全解压：拒绝越界路径，并校验压缩包完整性。"""
    staging = Path(staging)
    staging.mkdir(parents=True, exist_ok=True)
    root = staging.resolve()
    try:
        with zipfile.ZipFile(zip_path) as z:
            bad = z.testzip()
            if bad is not None:
                raise UpdateError(f"安装包已损坏（{bad}），请重新下载")
            for info in z.infolist():
                target = (root / info.filename).resolve()
                if target != root and root not in target.parents:
                    raise UpdateError("安装包包含非法路径，已中止更新")
            z.extractall(root)
    except zipfile.BadZipFile as e:
        raise UpdateError("下载的文件不是有效的 zip 安装包") from e


def locate_app_root(staging: Path, exe_name: str) -> Path:
    """压缩包可能多一层同名目录，这里定位真正的程序根目录。"""
    staging = Path(staging)
    entries = [p for p in staging.iterdir() if p.name != "__MACOSX"]
    cand = entries[0] if len(entries) == 1 and entries[0].is_dir() else staging
    if (cand / exe_name).exists() or (cand / "_internal").is_dir():
        return cand
    for sub in cand.iterdir():
        if sub.is_dir() and (sub / exe_name).exists():
            return sub
    raise UpdateError(
        f"安装包内未找到 {exe_name}，请确认 Release 上传的是 onedir 打包产物")


def target_dir() -> Path:
    """当前程序所在目录（打包后为 EXE 目录）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent.parent


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def ensure_writable(path: Path) -> None:
    """提前确认程序目录可写，避免下载完才发现没权限。"""
    probe = Path(path) / f".update_probe_{os.getpid()}"
    try:
        probe.write_text("ok", encoding="ascii")
        probe.unlink()
    except OSError as e:
        raise UpdateError(
            f"程序目录不可写（{path}）：{e}。请把程序放到用户目录，或以管理员身份运行") from e


# ---------------- 替换与重启 ----------------
# 注意：这里绝对不能用 DETACHED_PROCESS。实测在完全脱离控制台的情况下，
# powershell.exe 会立刻以退出码 0 结束，连脚本都不解析（表现为“只下载不覆盖”）。
# CREATE_NO_WINDOW 既隐藏窗口又能正常执行；CREATE_NEW_PROCESS_GROUP 让子进程
# 不受父进程控制台事件影响，父进程退出后它仍会继续跑完。
_LAUNCH_FLAGS = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP

_PS_TEMPLATE = r"""$ErrorActionPreference = 'SilentlyContinue'
$log = '__LOG__'
function Note($m) { Add-Content -LiteralPath $log -Value ((Get-Date -Format 'HH:mm:ss') + ' ' + $m) -Encoding UTF8 }
$target = '__TARGET__'
$src = '__SRC__'
$exe = '__EXE__'
$pidToWait = __PID__
Note "waiting for pid $pidToWait"
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Process -Id $pidToWait -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {
  Start-Sleep -Milliseconds 500
}
if (Get-Process -Id $pidToWait -ErrorAction SilentlyContinue) {
  Note "pid still alive after 60s, stopping it"
  Stop-Process -Id $pidToWait -Force
  Start-Sleep -Seconds 2
}

# 1) 备份当前程序文件（排除 data，绝不包含账号数据以外的用户目录）
$backup = Join-Path $env:TEMP ('tgm_update_backup_' + [guid]::NewGuid().ToString('N'))
Note "backup program files to $backup"
& robocopy $target $backup /E /XD "$target\data" data /NFL /NDL /NJH /NJS /R:2 /W:1 | Out-Null
Note "backup exit $LASTEXITCODE"

# 2) 覆盖程序文件，data 目录完全跳过
Note "copying from $src"
& robocopy $src $target /E /IS /IT /XD "$target\data" data /NFL /NDL /NJH /NJS /R:3 /W:1 | Out-Null
$rc = $LASTEXITCODE
Note "copy exit $rc"
if ($rc -ge 8) {
  Note "copy failed (rc=$rc), retry once after 2s"
  Start-Sleep -Seconds 2
  & robocopy $src $target /E /IS /IT /XD "$target\data" data /NFL /NDL /NJH /NJS /R:2 /W:2 | Out-Null
  Note "retry exit $LASTEXITCODE"
}

# 3) 启动新版本并确认进程存活，失败则回滚
$newExe = Join-Path $target $exe
$proc = Start-Process -FilePath $newExe -WorkingDirectory $target -PassThru
Start-Sleep -Seconds 8
$alive = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
if (-not $alive) {
  Note "new version exited within 8s, rolling back"
  if (Test-Path -LiteralPath $backup) {
    & robocopy $backup $target /E /IS /IT /XD "$target\data" data /NFL /NDL /NJH /NJS /R:3 /W:1 | Out-Null
    Note "rollback exit $LASTEXITCODE"
    Start-Process -FilePath $newExe -WorkingDirectory $target
    Note "rolled back and restarted old version"
  } else {
    Note "no backup available, rollback skipped"
  }
} else {
  Note "new version started ok (pid $($proc.Id))"
  Start-Sleep -Seconds 3
}
if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Recurse -Force }
Remove-Item -LiteralPath $src -Recurse -Force
Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force
"""


def render_script(install_dir: Path, source_dir: Path, exe_name: str, pid: int,
                  log_path: Path) -> str:
    """把模板渲染成可直接执行的 PowerShell 脚本文本。"""
    def q(text) -> str:
        return str(text).replace("'", "''")

    # 不用 str.format：PowerShell 的 { } 与格式占位符冲突
    return (_PS_TEMPLATE
            .replace("__LOG__", q(log_path))
            .replace("__TARGET__", q(install_dir))
            .replace("__SRC__", q(source_dir))
            .replace("__EXE__", q(exe_name))
            .replace("__PID__", str(int(pid))))


def launch_replacement(install_dir: Path, source_dir: Path, exe_name: str,
                       pid: int | None = None) -> Path:
    """写一个等待本进程退出的 PowerShell 脚本并启动，返回脚本路径。

    启动后会确认脚本真的跑起来了（日志出现首行）；否则抛 UpdateError，
    让界面提示用户手动下载，而不是静默失败。
    """
    pid = os.getpid() if pid is None else pid

    stamp = int(time.time() * 1000)
    script = Path(tempfile.gettempdir()) / f"tghub_update_{stamp}.ps1"
    log_path = Path(tempfile.gettempdir()) / f"tghub_update_{stamp}.log"
    script.write_text(render_script(install_dir, source_dir, exe_name, pid, log_path),
                      encoding="utf-8-sig")
    subprocess.Popen(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-WindowStyle", "Hidden", "-File", str(script)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, close_fds=True,
        creationflags=_LAUNCH_FLAGS,
    )

    deadline = time.time() + 6
    while time.time() < deadline:
        if log_path.exists() and log_path.stat().st_size > 0:
            return script
        time.sleep(0.2)
    raise UpdateError(
        "替换程序没有启动成功（PowerShell 未执行脚本）。"
        "可以点“打开下载页”手动下载安装包覆盖程序目录。")


def prepare_update(info: UpdateInfo, on_progress=None) -> Path:
    """下载 → 校验 → 解压，返回可直接覆盖到程序目录的源目录。"""
    work = Path(tempfile.mkdtemp(prefix="tghub_upd_"))
    zip_path = work / (info.asset_name or "update.zip")
    download_asset(info.asset_url, zip_path, info.asset_digest, on_progress)
    staging = work / "extracted"
    extract_package(zip_path, staging)
    exe_name = Path(sys.executable).name if getattr(sys, "frozen", False) else "Telegram_Manager.exe"
    root = locate_app_root(staging, exe_name)
    zip_path.unlink(missing_ok=True)  # 解压完成即释放安装包，避免临时目录占空间
    return root

