# Telegram Manager

Windows 10/11 桌面端 Telegram 多账号管理工具，中文界面。所有账号、Session、数据库与配置都只保存在本机，不上传任何服务器。

## 主要功能

- **多账号管理**：手机号验证码登录、二维码扫码登录、两步验证密码；每个账号独立 Session；备注、分组、批量启动/停止、单账号退出与重新登录。
- **连接与状态监控**：区分 Telegram 在线状态与客户端连接状态；显示最近连接/断线时间、未读数量、最新消息、自动重连与异常原因；每个账号独立的连接历史；后台事件循环健康检查。
- **消息中心**：统一查看所有账号的私聊、群组、频道消息；按账号/类型/关键词筛选；实时接收新消息、未读统计、标记已读、查看上下文、在工具内回复；图片与文件可下载查看。
- **后台运行**：关闭主界面后账号继续连接（最小化到托盘）；可开机自启动并静默驻留；网络中断自动重连，单个账号掉线不影响其他账号。
- **数据管理与迁移**：导出 AES-256-GCM 加密备份（Argon2id 派生密钥，密码至少 8 位）；导入时校验格式、SHA-256、SQLite 完整性并拒绝错误密码；导入前自动快照现有数据；支持自定义数据目录、定期本地快照。
- **远程更新**：启动时自动检查 GitHub Releases 正式版本，也可手动检查；显示版本、更新说明、文件大小与下载进度；下载后校验 SHA-256；独立 PowerShell 更新脚本在程序退出后替换文件，自动备份旧版本，新版本 8 秒内启动失败会回滚。

本工具不提供群发、批量骚扰或规避平台风控的功能；发送消息遵循 Telegram 官方权限与频率限制，遇到 FloodWait 会如实等待或报错。

## 直接使用（无需安装 Python）

1. 解压 `TelegramManager_EXE_v1.0.0.zip`，得到 `Telegram_Manager` 文件夹。
2. 双击 `Telegram_Manager.exe` 启动，首次运行会自动创建 `data/` 数据目录与数据库。
3. 在「设置」填写 `api_id` / `api_hash`（[my.telegram.org](https://my.telegram.org) → API development tools）。
4. 在「账号管理」添加账号并登录（验证码或二维码），国内网络通常需要在设置里启用代理。
5. 关闭窗口默认最小化到托盘，账号继续在后台连接；托盘菜单可退出。

数据目录默认在程序目录的 `data/`（`app.db`、`config.json`、`sessions/`、`backups/`、`media/`）。程序升级只覆盖程序文件，不会动 `data/`；也可以在「数据管理」里把数据目录改到其他磁盘。

## 跨电脑迁移

1. 旧电脑：数据管理 → 导出加密备份 → 设置备份密码。
2. 新电脑：安装同一版本程序 → 数据管理 → 从备份恢复 → 选择 ZIP 并输入同一密码。
3. 程序会先快照现有数据，再恢复数据库、Session 与配置，然后自动重启并检查各账号连接状态。

备份文件包含账号登录凭证，请自行保管，不要上传 GitHub 或公开分享；软件日志不会输出完整 Session。

## 从源码运行 / 构建

```bat
install.bat                :: 创建 .venv 并安装依赖
run.bat                    :: 源码运行
build_exe.bat              :: PyInstaller 打包到 dist\Telegram_Manager
```

依赖：Python 3.10+、PySide6-Essentials、Telethon、cryptography、argon2-cffi、qrcode、python-socks、certifi。

## 目录结构

```
main.py                 程序入口（单实例、主题、静默启动）
app/
  config.py             配置与 DPAPI 加密存储
  db.py                 SQLite 数据层（账号/会话/消息/连接事件）
  paths.py              程序目录与数据目录
  core/
    tg_manager.py       Telethon 客户端、登录、消息、重连
    backend.py          后台线程与界面事件桥接
    backup.py           加密备份与恢复
    autostart.py        HKCU 开机启动
    updater.py          GitHub Release 检查/下载/替换/回滚
    task_engine.py      群组顺序发言任务（旧版能力保留）
  ui/                   各页面与主题
tools/publish_release.py  发布到 GitHub Releases（仅维护者使用）
```

## 合规说明

请只管理你本人拥有或已获授权使用的 Telegram 账号，遵守 Telegram 服务条款与所在地法律。软件不绕过任何平台限制。

## 许可证

MIT，见 `LICENSE`。
